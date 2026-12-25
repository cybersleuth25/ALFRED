import React, { memo, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  ArrowUp,
  CaretLeft,
  CaretUp,
  GearSix,
  Pause,
  Play,
  ShieldCheck,
  SkipBack,
  SkipForward,
  SpeakerHigh,
  SpeakerSlash,
  Warning,
} from "@phosphor-icons/react";
import ButlerMascot from "./ButlerMascot";
import Core from "../ui/Core";
import { greeting } from "../lib/greeting";
import { moodFor, type Stand } from "../mascot/butlerBot";

// The notch: Alfred's place at the top of the screen.
// hidden (only a 240×6 wake strip) → compact (34 high) → expanded.
// Compact has two widths. While there are words to read it fits them; when something merely goes on (a song, a
// focus session, a meeting) it rests at just the butler and one small sign of it, so it stays out of the way.
// Its bottom hem is the clock: how far the song or the focus block has come, how long an approval still waits.

type OrbState = "idle" | "listening" | "processing" | "speaking";
type Mode = "hidden" | "compact" | "expanded";
type View = "overview" | "approval" | "health" | "settings";

export interface PendingApproval {
  tool: string;
  summary: string;
  expires_in: number;
  /** The same request in plain words, for the approval card */
  ask?: string;
  can_always?: boolean;
  /** Increases with every new request, so two identical requests are still told apart */
  id?: number;
}

/** A reminder or sentry alert from the event stream: the notch peeks, the butler may step out */
export interface NotchAlert {
  id: number;
  kind: "reminder" | "sentry";
  text: string;
}

export interface DynamicIslandProps {
  orbState: OrbState;
  persona: { name: string; display_name: string; color: string; secondary_color?: string };
  latestTranscript?: string;
  onSwitchPersona: (name: string) => void;
  sentryActive?: boolean;
  approval?: PendingApproval | null;
  alert?: NotchAlert | null;
  /** He is muted: he neither listens nor speaks until called back */
  halted?: boolean;
  onToggleHalt?: () => void;
  /** Alfred's sentence is frozen mid-word; the notch shows a resume button instead of pause */
  paused?: boolean;
  onTogglePause?: () => void;
  /** Live focus / meeting state from the event stream, so the notch reacts at once instead of on its next poll */
  focusState?: { active: boolean; phase: string; remaining: number } | null;
  meetingState?: { active: boolean; elapsed_seconds: number; title?: string } | null;
  /** Goes up whenever a coding job starts, ends or is answered */
  codingVersion?: number;
  /** The pending approval ran out of time (the backend drops it silently) */
  onApprovalExpire?: () => void;
  /** Rendered inside the frameless desktop window (desktop_island.py) */
  standalone?: boolean;
  onClose?: () => void;
}

// Polled snapshots carry `at` (ms) so the clocks can tick locally between polls
interface FocusState {
  active: boolean;
  phase: string;
  remaining: number;
  at: number;
}

interface NowPlaying {
  song: string;
  artist: string;
  playing: boolean;
  progress_ms?: number;
  duration_ms?: number;
  at: number;
}

interface MeetingStatus {
  active: boolean;
  elapsed_seconds: number;
  title?: string;
  at: number;
}

interface CodingJob {
  name: string;
  state: "running" | "done" | "failed";
}

interface HealthCheck {
  id: string;
  label: string;
  ok: boolean;
  detail?: string;
  fix?: string;
}

// What is going on, most relevant first; the compact notch only has room for the top one
type Activity = "approval" | "muted" | "voice" | "meeting" | "focus" | "coding" | "music" | "sentry";
const ACTIVITY_W: Record<Activity, number> = { approval: 0, muted: 16, voice: 20, meeting: 48, focus: 36, coding: 20, music: 20, sentry: 14 };

declare global {
  interface Window {
    pywebview?: {
      api?: {
        set_shape?: (x: number, y: number, w: number, h: number, r: number, hidden: boolean) => void;
        close?: () => void;
        butler_out?: (reason: string, accent: string) => void;
        butler_home?: () => void;
      };
    };
    /** Called by desktop_island.py when the desktop butler is clicked / back home */
    __alfredNotch?: { open: () => void; butlerBack: () => void };
  }
}

// ── Layout ──
const W = 600;
const COLUMN = 176; // his side of the open notch
const HIDDEN = { w: 184, h: 0, r: 14 };
const COMPACT_H = 34;
const CANVAS_H = 260;
// Closed, the notch's edge cuts him off at the chest; open, he stands on it
const STAND = { away: { x: 25, y: 84, r: 11.6 }, compact: { x: 25, y: 42.6, r: 11.6 } };
const CORE = 100; // Jarvis and Friday are the core itself: drawn once at this size, then scaled
const SPRING = "cubic-bezier(0.3, 1.25, 0.4, 1)";
const SETTLE = "cubic-bezier(0.4, 0, 0.2, 1)";
const PERSONAS = [
  { id: "alfred", label: "Alfred" },
  { id: "jarvis", label: "Jarvis" },
  { id: "friday", label: "Friday" },
];

const CSS = `
.ci { font-family: "Geist Variable", system-ui, "Segoe UI", sans-serif; }
.ci .view { position:absolute; inset:0; opacity:0; visibility:hidden; transform: translateY(-4px); transition: opacity .14s ease-in, transform .14s ease-in, visibility 0s .14s; }
.ci .view.on { opacity:1; visibility:visible; transform:none; transition: opacity .28s ease-out .12s, transform .3s ${SPRING} .12s; }
.ci .say { font-family: var(--voice); font-weight: var(--voice-weight); letter-spacing: var(--voice-tracking); font-size: 19px; line-height: 23px; color: var(--ink); text-wrap: pretty; }
.ci .say.long { font-size: 16px; line-height: 20px; }
.ci .btn { height:30px; border-radius:999px; background:var(--surface-2); color:var(--ink); font-weight:500; font-size:12px; padding:0 13px; display:inline-flex; align-items:center; justify-content:center; gap:6px; white-space:nowrap; transition: background .16s, transform .16s; }
.ci .btn:hover { background:var(--surface-3); }
.ci .btn:active, .ci .ico:active { transform: scale(.95); }
.ci .btn.primary { background:var(--accent); color:var(--accent-ink); }
.ci .btn.primary:hover { filter: brightness(1.08); }
.ci .btn:disabled { opacity:.5; pointer-events:none; }
.ci .ico { width:26px; height:26px; flex:none; border-radius:999px; color:var(--ink-3); display:grid; place-items:center; transition: background .16s, color .16s, transform .16s; }
.ci .ico:hover { background:var(--surface-2); color:var(--ink); }
.ci .ico.on { color:var(--accent); }
.ci :is(.btn, .ico, .row, input):focus-visible { outline:2px solid var(--accent); outline-offset:1px; }
.ci input:focus-visible { outline-width:1px; border-radius:999px !important; }
.ci .slot { min-width:0; height:42px; border-radius:12px; background:var(--surface); display:flex; align-items:center; gap:10px; padding:0 8px 0 12px; }
.ci .row { width:100%; min-height:29px; display:flex; align-items:center; gap:10px; font-size:12.5px; color:var(--ink); text-align:left; border-radius:8px; }
.ci .seg { height:26px; padding:0 11px; border-radius:999px; font-size:12px; color:var(--ink-2); }
.ci .seg.on { background:var(--accent); color:var(--accent-ink); font-weight:500; }
.ci .sw { margin-left:auto; flex:none; width:30px; height:18px; border-radius:999px; background:var(--surface-3); position:relative; transition: background .2s; }
.ci .sw::after { content:""; position:absolute; top:3px; left:3px; width:12px; height:12px; border-radius:50%; background:var(--ink-2); transition: transform .24s ${SPRING}, background .2s; }
.ci [aria-checked="true"] .sw { background:var(--accent); }
.ci [aria-checked="true"] .sw::after { transform: translateX(12px); background:var(--accent-ink); }
@keyframes ci-rec { 0%,100% { opacity:1 } 50% { opacity:.35 } }
.ci .rec { width:8px; height:8px; flex:none; border-radius:50%; background:var(--danger); animation: ci-rec 2s steps(1) infinite; }
.ci .bars { display:flex; align-items:center; gap:2.5px; flex:none; }
.ci .bars i { display:block; width:2.5px; height:12px; border-radius:2px; background:var(--accent); transform-origin:center; transform: scaleY(.3); }
.ci .bars.work i { height:4px; width:4px; border-radius:50%; transform:none; }
@media (prefers-reduced-motion: reduce) { .ci .rec { animation:none } .ci .view, .ci .view.on { transition-duration:.01s; transition-delay:0s } }
`;

const clock = (sec: number) => `${Math.floor(sec / 60)}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;

/** A choice kept on this computer */
function useStored(key: string, fallback: boolean): [boolean, () => boolean] {
  const [on, setOn] = useState(() => {
    try {
      return (localStorage.getItem(key) ?? String(fallback)) === "true";
    } catch {
      return fallback;
    }
  });
  const toggle = () => {
    setOn(!on);
    try {
      localStorage.setItem(key, String(!on));
    } catch {
      // storage unavailable; the choice lasts for this session
    }
    return !on;
  };
  return [on, toggle];
}

export const DynamicIsland: React.FC<DynamicIslandProps> = ({
  orbState,
  persona,
  latestTranscript = "",
  onSwitchPersona,
  sentryActive = false,
  approval = null,
  alert = null,
  halted = false,
  onToggleHalt,
  paused = false,
  onTogglePause,
  focusState = null,
  meetingState = null,
  codingVersion = 0,
  onApprovalExpire,
  standalone = false,
  onClose,
}) => {
  const [hovered, setHovered] = useState(false);
  const [open, setOpen] = useState(false);
  // Summary of the approval whose card is unfolded (null: folded, or the butler went to fetch you)
  const [approvalCard, setApprovalCard] = useState<string | null>(null);
  const [recentCaption, setRecentCaption] = useState(false);
  const [lastWords, setLastWords] = useState(false); // still worth reading if the notch is opened now
  const [finished, setFinished] = useState(false);
  const [greets, setGreets] = useState(false);
  const [sleepy, setSleepy] = useState(false);
  const [focus, setFocus] = useState<FocusState | null>(null);
  const [music, setMusic] = useState<NowPlaying | null>(null);
  const [newSong, setNewSong] = useState(false);
  const [focusTotal, setFocusTotal] = useState({ phase: "", total: 0 });
  const [meeting, setMeeting] = useState<MeetingStatus | null>(null);
  const [coding, setCoding] = useState<CodingJob | null>(null);
  const [checks, setChecks] = useState<HealthCheck[]>([]);
  const [page, setPage] = useState<"overview" | "health" | "settings">("overview");
  const [now, setNow] = useState(() => Date.now());
  const [peek, setPeek] = useState<{ text: string; bell: boolean } | null>(null);
  const [butlerOut, setButlerOut] = useState(false);
  const [earOn, setEarOn] = useState(false);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [reply, setReply] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [trusted, setTrusted] = useState(0);
  const [approvalDeadline, setApprovalDeadline] = useState(0);

  const rootRef = useRef<HTMLDivElement>(null);
  const islandRef = useRef<HTMLDivElement>(null);
  const textMeasureRef = useRef<HTMLSpanElement>(null);
  const [measuredTextWidth, setMeasuredTextWidth] = useState(110);

  // Resting on the notch opens it; it folds shortly after the pointer leaves unless you clicked inside
  const [openOnHover, toggleOpenOnHover] = useStored("alfred_notch_open_on_hover", false);
  const hoverOpened = useRef(false);
  // Desktop window only: he steps out of the notch when something needs you
  const [desktopButler, toggleDesktopButler] = useStored("alfred_notch_desktop_butler", true);

  const leaveTimer = useRef<number | undefined>(undefined);
  const lastShape = useRef("");
  const prevOrb = useRef(orbState);

  const accent = persona.color || "#d4a956";
  const honorific = persona.name === "friday" ? "boss" : "sir";
  // Alfred is a butler and keeps his mascot; Jarvis and Friday are the core itself
  const isAlfred = persona.name.toLowerCase() === "alfred";
  const name = PERSONAS.find((p) => p.id === persona.name.toLowerCase())?.label ?? persona.display_name;

  const handleClose = () => {
    if (standalone && window.pywebview?.api?.close) window.pywebview.api.close();
    else if (standalone) window.close();
    onClose?.();
  };

  // ── Live clocks (ticked locally between polls) ──
  const since = (at: number) => Math.max(0, (now - at) / 1000);
  const focusLeft = focus?.active ? Math.max(0, Math.round(focus.remaining - since(focus.at))) : 0;
  const focusFrac = focus?.active && focusTotal.total ? 1 - focusLeft / focusTotal.total : 0;
  const musicDur = music?.duration_ms ?? 0;
  const musicPos = music && musicDur ? Math.min(musicDur, (music.progress_ms ?? 0) + (music.playing ? since(music.at) * 1000 : 0)) : 0;
  const meetingElapsed = meeting?.active ? Math.round(meeting.elapsed_seconds + since(meeting.at)) : 0;
  const failing = checks.filter((c) => !c.ok);
  const approvalKey = approval ? approval.id ?? approval.summary : null;
  const approvalLeft = approval && approvalDeadline ? Math.max(0, Math.round((approvalDeadline - now) / 1000)) : approval?.expires_in ?? 0;

  const voice = !halted && orbState !== "idle";
  const activity: Activity | null = approval
    ? "approval"
    : halted
    ? "muted"
    : voice
    ? "voice"
    : meeting?.active
    ? "meeting"
    : focus?.active
    ? "focus"
    : coding?.state === "running"
    ? "coding"
    : music?.playing
    ? "music"
    : sentryActive
    ? "sentry"
    : null;

  // What he says; a song's name is not his words, so it only shows while the notch is closed
  const said =
    reply ??
    peek?.text ??
    (approval
      ? `May I have a word, ${honorific}?`
      : halted
      ? `Muted. Say “${name}, wake up” when you want me.`
      : orbState === "listening"
      ? `Listening, ${honorific}…`
      : orbState === "processing"
      ? "One moment…"
      : latestTranscript && (recentCaption || orbState === "speaking")
      ? latestTranscript
      : null);
  const line = said ?? (open && lastWords ? latestTranscript : greeting(honorific));
  const long = line.length > 66;
  const caption =
    said ??
    (activity === "meeting"
      ? meeting?.title || "Taking notes"
      : activity === "focus"
      ? focus?.phase === "focus"
        ? "Focusing"
        : "On a break"
      : activity === "coding"
      ? `Working on ${coding?.name}`
      : music?.playing
      ? `${music.song}, ${music.artist}`
      : line);

  useLayoutEffect(() => {
    let gone = false;
    const measure = () => {
      const w = Math.ceil(textMeasureRef.current?.offsetWidth ?? 0);
      if (w > 0 && !gone) setMeasuredTextWidth(w);
    };
    measure();
    void document.fonts?.ready.then(measure);
    return () => {
      gone = true;
    };
  }, [caption]);

  // In the console it hangs between the clock and the buttons; it may never grow over them
  const [maxCompact, setMaxCompact] = useState(460);
  useEffect(() => {
    if (standalone) return;
    const fit = () => {
      const left = document.querySelector("[data-topbar='left']")?.getBoundingClientRect().right;
      if (left) setMaxCompact(Math.max(120, Math.min(460, 2 * (window.innerWidth / 2 - left - 18))));
    };
    const id = window.setTimeout(fit, 60); // after the new persona's name has been laid out
    void document.fonts?.ready.then(fit);
    window.addEventListener("resize", fit);
    return () => {
      window.clearTimeout(id);
      window.removeEventListener("resize", fit);
    };
  }, [standalone, persona.name]);

  // ── Mode / view resolution ──
  const words = voice || recentCaption || !!peek || !!reply || !!approval || finished || newSong;
  const goingOn = !!activity && activity !== "sentry";
  const showApproval = !!approval && approvalCard === approval.summary;
  const mode: Mode = open || showApproval ? "expanded" : hovered || words || goingOn ? "compact" : "hidden";
  const view: View = approval && (showApproval || open) ? "approval" : page === "health" && !failing.length ? "overview" : page;
  const resting = mode === "compact" && !hovered && !words;

  const slots = [!!music, !!focus?.active, !!meeting?.active, !!coding].filter(Boolean).length;
  const height = view === "approval" ? 184 : view === "settings" ? 210 : view === "health" ? 190 : (slots ? 208 : 162) + (long ? 38 : 0);
  const activityW = activity ? ACTIVITY_W[activity] : 0;
  const size =
    mode === "expanded"
      ? { w: W, h: height, r: 24 }
      : mode === "compact"
      ? {
          w: resting ? 50 + activityW + 16 : Math.max(Math.min(160, maxCompact), Math.min(maxCompact, 50 + measuredTextWidth + (activityW ? activityW + 12 : 0) + 18)),
          h: COMPACT_H,
          r: 15,
        }
      : HIDDEN;

  const stand: Stand = mode === "expanded" ? { x: 88, y: height - 13, r: 40 } : mode === "compact" ? STAND.compact : STAND.away;
  const core = mode === "expanded" ? { x: 88, y: height / 2, d: 92 } : { x: 25, y: mode === "compact" ? COMPACT_H / 2 : -20, d: 24 };

  const mood = moodFor({
    approval: !!approval,
    bell: !!peek?.bell,
    halted,
    orb: orbState,
    finished,
    greeting: greets,
    notes: !!meeting?.active || coding?.state === "running",
    focus: !!focus?.active && focus.phase === "focus",
    music: !!music?.playing,
    sleepy: sleepy && !hovered && !open,
  });

  const hem =
    activity === "approval"
      ? approval && approval.expires_in > 0
        ? approvalLeft / approval.expires_in
        : 0
      : focus?.active
      ? focusFrac
      : music && musicDur
      ? musicPos / musicDur
      : 0;

  // ── Background polling ──
  const applyFocus = useCallback((f: Omit<FocusState, "at"> | null) => {
    if (!f || typeof f.remaining !== "number") return;
    setFocus({ ...f, at: Date.now() });
    // The API gives only what's left, so the longest we've seen this phase stands in for its length
    setFocusTotal((prev) => (prev.phase !== f.phase || f.remaining > prev.total ? { phase: f.phase, total: f.remaining } : prev));
  }, []);
  const readMusic = useCallback(async () => {
    const s = await fetch("/api/spotify/now_playing").then((r) => (r.ok ? r.json() : null)).catch(() => null);
    setMusic(s?.song ? { ...s, at: Date.now() } : null);
  }, []);
  const readCoding = useCallback(async () => {
    const d = await fetch("/api/coding/now").then((r) => (r.ok ? r.json() : null)).catch(() => null);
    setCoding(d?.job ?? null);
  }, []);

  useEffect(() => {
    const poll = async () => {
      const get = (u: string) => fetch(u).then((r) => (r.ok ? r.json() : null)).catch(() => null);
      const [f, a, m] = await Promise.all([get("/api/focus/status"), get("/api/acoustic/status"), get("/api/meeting/status"), readMusic(), readCoding()]);
      const at = Date.now();
      applyFocus(f);
      if (a) setEarOn(!!a.active);
      setMeeting(m && typeof m.active === "boolean" ? { ...m, at } : null);
      setNow(at);
    };
    void poll();
    const id = window.setInterval(poll, 6000);
    return () => window.clearInterval(id);
  }, [applyFocus, readMusic, readCoding]);

  useEffect(() => {
    if (codingVersion) void readCoding();
  }, [codingVersion, readCoding]);

  useEffect(() => {
    const poll = async () => {
      const h = await fetch("/api/health").then((r) => r.json()).catch(() => null);
      if (Array.isArray(h?.checks)) setChecks(h.checks);
    };
    void poll();
    const id = window.setInterval(poll, 30_000);
    return () => window.clearInterval(id);
  }, []);

  // Live state from the event stream beats the 6 s poll: a session that just started shows now
  useEffect(() => {
    if (focusState) applyFocus(focusState);
  }, [focusState, applyFocus]);
  useEffect(() => {
    if (meetingState) setMeeting({ ...meetingState, at: Date.now() });
  }, [meetingState]);

  // The approval's countdown runs from the moment it arrived, and takes the card down at zero
  useEffect(() => {
    if (!approval) {
      setApprovalDeadline(0);
      return;
    }
    const t = Date.now();
    setApprovalDeadline(t + Math.max(0, approval.expires_in) * 1000);
    setNow(t);
  }, [approvalKey]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (approval && approvalDeadline && now >= approvalDeadline) onApprovalExpire?.();
  }, [approval, approvalDeadline, now, onApprovalExpire]);

  // A reply shown in the notch (screen read, typed answer) steps aside after a while
  useEffect(() => {
    if (!reply) return;
    const id = window.setTimeout(() => setReply(null), 15_000);
    return () => window.clearTimeout(id);
  }, [reply]);

  // One-second tick while a clock is running
  const ticking = !!(music?.playing || meeting?.active || focus?.active || approval);
  useEffect(() => {
    if (!ticking) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [ticking]);

  // ── A new song says its name, then the notch goes back to resting ──
  const song = music?.playing ? music.song : "";
  useEffect(() => {
    setNewSong(!!song);
    if (!song) return;
    const id = window.setTimeout(() => setNewSong(false), 5000);
    return () => window.clearTimeout(id);
  }, [song]);

  // ── New caption peeks for a few seconds ──
  useEffect(() => {
    if (!latestTranscript) return;
    setRecentCaption(true);
    setLastWords(true);
    setReply(null);
    const ids = [window.setTimeout(() => setRecentCaption(false), 5000), window.setTimeout(() => setLastWords(false), 120_000)];
    return () => ids.forEach((id) => window.clearTimeout(id));
  }, [latestTranscript]);

  // ── Finished speaking: a small bow ──
  useEffect(() => {
    const was = prevOrb.current;
    prevOrb.current = orbState;
    if (was === "speaking" && orbState === "idle") {
      setFinished(true);
      const id = window.setTimeout(() => setFinished(false), 1700);
      return () => window.clearTimeout(id);
    }
  }, [orbState]);

  // ── Opened: he waves ──
  useEffect(() => {
    if (!open) return;
    setGreets(true);
    const id = window.setTimeout(() => setGreets(false), 1500);
    return () => window.clearTimeout(id);
  }, [open]);

  // ── Dozes off after two quiet minutes ──
  useEffect(() => {
    setSleepy(false);
    if (orbState !== "idle") return;
    const id = window.setTimeout(() => setSleepy(true), 120_000);
    return () => window.clearTimeout(id);
  }, [orbState, latestTranscript]);

  // ── Desktop butler: steps out onto the desktop to fetch you, hops back after ~6 s ──
  const butlerCtx = useRef({ enabled: desktopButler && isAlfred, accent, open, approval: approval?.summary ?? null });
  useEffect(() => {
    butlerCtx.current = { enabled: desktopButler && isAlfred, accent, open, approval: approval?.summary ?? null };
  });
  const stepOut = useCallback(
    (reason: string) => {
      const api = window.pywebview?.api;
      const b = butlerCtx.current;
      if (!standalone || !b.enabled || b.open || !api?.butler_out) return false;
      api.butler_out(reason, b.accent);
      setButlerOut(true);
      return true;
    },
    [standalone]
  );
  const butlerBack = useCallback(() => {
    setButlerOut(false);
    // Back without being clicked: open the card he went out about
    setApprovalCard(butlerCtx.current.approval);
  }, []);
  useEffect(() => {
    window.__alfredNotch = { open: () => setOpen(true), butlerBack };
    return () => {
      delete window.__alfredNotch;
    };
  }, [butlerBack]);
  // Opening the notch calls him home; never leave the notch empty if Python doesn't answer
  useEffect(() => {
    if (!butlerOut) return;
    if (mode === "expanded") window.pywebview?.api?.butler_home?.();
    const id = window.setTimeout(butlerBack, 10_000);
    return () => window.clearTimeout(id);
  }, [butlerOut, mode, butlerBack]);

  // ── A new approval opens its card, or sends the butler out to fetch you first ──
  useEffect(() => {
    if (!approval) return;
    setApprovalCard(stepOut("approval") ? null : approval.summary);
  }, [approvalKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── Reminders and sentry alerts peek in the notch (and the butler steps out) ──
  useEffect(() => {
    if (!alert) return;
    const reminder = alert.kind === "reminder";
    setPeek({ text: alert.text, bell: true });
    setReply(null);
    stepOut(alert.kind);
    const id = window.setTimeout(() => setPeek(null), reminder ? 12_000 : 7000);
    return () => window.clearTimeout(id);
  }, [alert?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── Close: Esc, click outside, window blur (desktop) ──
  const close = useCallback(() => {
    setOpen(false);
    setPage("overview");
  }, []);
  const fold = useCallback(() => {
    close();
    setApprovalCard(null);
  }, [close]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") fold();
      if (e.ctrlKey && e.altKey && e.key.toLowerCase() === "a") setOpen((o) => !o);
    };
    const onDown = (e: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) close();
    };
    const onBlur = () => standalone && close();
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onDown);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onDown);
      window.removeEventListener("blur", onBlur);
    };
  }, [fold, close, standalone]);

  // ── Desktop window: report the island's live shape so the window can clip to it ──
  useEffect(() => {
    const el = islandRef.current;
    if (!standalone || !el) return;
    // Told whenever the notch changes size, which while it moves is every frame, and otherwise never
    const tell = () => {
      const api = window.pywebview?.api;
      if (!api?.set_shape) return;
      const r = el.getBoundingClientRect();
      const radius = parseFloat(getComputedStyle(el).borderBottomLeftRadius) || 0;
      const shape = [r.left, r.top, r.width, r.height, radius].map((v) => Math.round(v * 2) / 2).join(",");
      if (shape === lastShape.current) return;
      lastShape.current = shape;
      api.set_shape(r.left, r.top, r.width, r.height, radius, r.height < 2);
    };
    const seen = new ResizeObserver(tell);
    seen.observe(el);
    window.addEventListener("pywebviewready", tell);
    const again = window.setInterval(tell, 1000); // a missed one would leave the window the wrong size
    return () => {
      seen.disconnect();
      window.removeEventListener("pywebviewready", tell);
      window.clearInterval(again);
    };
  }, [standalone]);

  // ── Hover with a 14px forgiving margin (padding on the root) ──
  const onEnter = () => {
    window.clearTimeout(leaveTimer.current);
    setHovered(true);
    if (openOnHover && !open) {
      hoverOpened.current = true;
      setOpen(true);
    }
  };
  const onLeave = () => {
    window.clearTimeout(leaveTimer.current);
    leaveTimer.current = window.setTimeout(() => {
      setHovered(false);
      if (hoverOpened.current) {
        hoverOpened.current = false;
        close();
      }
    }, openOnHover ? 650 : 550);
  };

  // How many commands are trusted with "Always" (shown so they can be forgotten)
  useEffect(() => {
    if (page !== "settings") return;
    fetch("/api/approval")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setTrusted(d?.trusted ?? 0))
      .catch(() => undefined);
  }, [page]);

  // ── Actions ──
  const post = (url: string, body: unknown) =>
    fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  const send = async (e: React.FormEvent) => {
    e.preventDefault();
    const cmd = input.trim();
    if (!cmd || sending) return;
    setInput("");
    setSending(true);
    try {
      const d = await (await post("/api/command", { command: cmd })).json();
      setReply(d.reply || d.error || null);
    } catch {
      setReply(`I couldn't reach the house, ${honorific}.`);
    } finally {
      setSending(false);
    }
  };

  const decide = async (decision: "confirm" | "cancel" | "always") => {
    setBusy(decision);
    try {
      const r = await post("/api/approval", { decision });
      const d = await r.json();
      if (d.result) setReply(String(d.result).slice(0, 220));
      else if (r.status === 409) {
        setReply("That request had already been answered or timed out.");
        onApprovalExpire?.();
      } else if (!r.ok) setReply("That didn't go through.");
    } catch {
      setReply("That didn't go through.");
    } finally {
      setBusy(null);
    }
  };

  const quick = async (key: string, fn: () => Promise<unknown>) => {
    if (busy) return; // one at a time: a second click would start the day's summary all over again
    setBusy(key);
    try {
      await fn();
    } catch {
      setReply("That didn't go through.");
    } finally {
      setBusy(null);
    }
  };

  const control = (action: "pause" | "resume" | "next" | "previous") =>
    quick(action, async () => {
      // the button answers at once; what Spotify says a moment later is what stays
      if (action === "pause" || action === "resume")
        setMusic((m) => m && { ...m, playing: action === "resume", progress_ms: musicPos, at: Date.now() });
      const d = await (await post("/api/spotify/control", { action })).json();
      if (!d.ok) setReply("Spotify didn't take that. It may not be open anywhere.");
      window.setTimeout(readMusic, 600);
    });
  const toggleFocus = () =>
    quick("focus", () =>
      post("/api/focus/toggle", { action: "toggle" })
        .then(() => fetch("/api/focus/status"))
        .then((r) => r.json())
        .then(applyFocus)
    );
  const readScreen = () =>
    quick("screen", () =>
      post("/api/screen/copilot", { query: "Analyze my screen for actionable assistance", mode: "general" })
        .then((r) => r.json())
        .then((d) => setReply(d.analysis ? String(d.analysis).slice(0, 260) : "I couldn't make out your screen."))
    );
  const debrief = () =>
    quick("debrief", () => post("/api/debrief/run", { speak: true }).then((r) => r.json()).then((d) => setReply(d.spoken_text ?? "That's your day.")));
  const toggleEar = () =>
    quick("ear", () => post("/api/acoustic/toggle", { enabled: !earOn }).then((r) => r.json()).then((d) => setEarOn(!!d.active)));

  const show = (v: View) => `view ${mode === "expanded" && view === v ? "on" : ""}`;
  const foldButton = (
    <Ico label="Fold" onClick={fold}>
      <CaretUp size={14} weight="bold" />
    </Ico>
  );

  return (
    <div
      ref={rootRef}
      className={`ci ${standalone ? "absolute" : "fixed"} top-0 left-1/2 -translate-x-1/2 ${approval ? "z-[70]" : "z-[60]"} select-none`}
      style={{ padding: "0 14px 14px", ["--accent" as string]: accent } as React.CSSProperties}
      onMouseEnter={onEnter}
      onMouseLeave={onLeave}
    >
      <style>{CSS}</style>

      {/* Hidden text measurer for dynamic width */}
      <span ref={textMeasureRef} className="invisible absolute -top-[9999px] left-0 pointer-events-none whitespace-nowrap text-[12.5px]" aria-hidden>
        {caption}
      </span>

      {/* Wake strip: the only hit area while hidden */}
      <div className="absolute top-0 left-1/2 -translate-x-1/2" style={{ width: 240, height: 6 }} />

      {/* Island */}
      <div
        ref={islandRef}
        className={`relative mx-auto bg-black ${standalone ? "" : "shadow-[0_10px_34px_rgba(0,0,0,0.5)]"}`}
        style={{
          width: size.w,
          height: size.h,
          borderRadius: `0 0 ${size.r}px ${size.r}px`,
          transition:
            mode === "hidden"
              ? `width .38s ${SETTLE}, height .32s ${SETTLE}, border-radius .3s`
              : `width .45s ${SPRING}, height .45s ${SPRING}, border-radius .35s`,
          cursor: mode === "compact" ? "pointer" : "default",
        }}
        onClick={() => mode === "compact" && setOpen(true)}
        onPointerDownCapture={() => {
          hoverOpened.current = false; // clicking inside keeps a hover-opened notch open
        }}
      >
        <div className="absolute inset-0 overflow-hidden" style={{ borderRadius: "inherit" }}>
          {/* ── Him: he stands in the same place whether the notch is open or closed ── */}
          <div className="absolute left-0 top-0 transition-opacity duration-200" style={{ width: COLUMN, height: CANVAS_H, opacity: butlerOut ? 0 : 1, pointerEvents: mode === "expanded" ? "auto" : "none" }}>
            {isAlfred ? (
              <ButlerMascot mood={mood} width={COLUMN} height={CANVAS_H} stand={stand} accent={accent} interactive={mode === "expanded"} asleep={mode === "hidden" || butlerOut} />
            ) : (
              <div
                className="absolute left-0 top-0"
                style={{ width: CORE, height: CORE, transform: `translate(${core.x - CORE / 2}px, ${core.y - CORE / 2}px) scale(${core.d / 0.92 / CORE})`, transition: `transform .55s ${SPRING}` }}
              >
                <Core state={orbState} halted={halted} paused={paused} connected color={accent} compact asleep={mode === "hidden"} />
              </div>
            )}
          </div>

          {/* ── Compact ── */}
          <div className={`view ${mode === "compact" ? "on" : ""}`} style={{ height: COMPACT_H }} role="status">
            <div className={`flex h-full items-center pl-[50px] pr-4 ${resting ? "" : "gap-3"}`}>
              <p className={`min-w-0 flex-1 truncate text-[12.5px] text-ink transition-opacity duration-200 ${resting ? "w-0 opacity-0" : ""}`}>{caption}</p>
              <Sign activity={activity} thinking={orbState === "processing"} clock={activity === "meeting" ? clock(meetingElapsed) : clock(focusLeft)} />
            </div>
          </div>

          {/* ── Open ── */}
          <div className={show("overview")}>
            <div className="flex h-full flex-col gap-2.5 pb-3.5 pr-4 pt-3" style={{ paddingLeft: COLUMN }}>
              <div className="flex min-h-[46px] flex-1 items-start gap-2">
                <p className={`say min-w-0 flex-1 pt-0.5 ${long ? "long line-clamp-4" : "line-clamp-2"}`}>{line}</p>
                <div className="flex shrink-0 items-center">
                  {failing.length > 0 && (
                    <Ico label={failing.length === 1 ? "One thing needs attention" : `${failing.length} things need attention`} onClick={() => setPage("health")} className="!text-warn">
                      <Warning size={16} />
                    </Ico>
                  )}
                  {onTogglePause && !halted && (orbState === "speaking" || paused) && (
                    <Ico label={paused ? "Go on" : "Pause him"} on={paused} onClick={onTogglePause}>
                      {paused ? <Play size={14} weight="fill" /> : <Pause size={14} weight="fill" />}
                    </Ico>
                  )}
                  {onToggleHalt && (
                    <Ico label={halted ? "Unmute" : "Mute"} on={halted} onClick={onToggleHalt}>
                      {halted ? <SpeakerSlash size={16} weight="fill" /> : <SpeakerHigh size={16} />}
                    </Ico>
                  )}
                  <Ico label="Settings" onClick={() => setPage("settings")}>
                    <GearSix size={16} />
                  </Ico>
                  {foldButton}
                </div>
              </div>

              {slots > 0 && (
                <div className="flex gap-2">
                  {music && (
                    <div className="slot flex-[2_1_0%]">
                      <Bars still={!music.playing} />
                      <div className="min-w-0 flex-1 leading-tight">
                        <p className="truncate text-[12.5px] text-ink">{music.song}</p>
                        <p className="truncate text-[11.5px] text-ink-3">{music.artist}</p>
                      </div>
                      <div className="flex shrink-0">
                        {slots < 3 && (
                          <Ico label="Previous song" onClick={() => control("previous")}>
                            <SkipBack size={14} weight="fill" />
                          </Ico>
                        )}
                        <Ico label={music.playing ? "Pause the music" : "Play"} onClick={() => control(music.playing ? "pause" : "resume")} className="!text-ink">
                          {music.playing ? <Pause size={15} weight="fill" /> : <Play size={15} weight="fill" />}
                        </Ico>
                        <Ico label="Next song" onClick={() => control("next")}>
                          <SkipForward size={14} weight="fill" />
                        </Ico>
                      </div>
                    </div>
                  )}
                  {focus?.active && <Slot top={clock(focusLeft)} under={focus.phase === "focus" ? "of focus left" : "of break left"} />}
                  {meeting?.active && <Slot mark={<span className="rec" />} top={clock(meetingElapsed)} under={meeting.title || "Taking notes"} />}
                  {coding && (
                    <Slot
                      mark={coding.state === "running" ? <Bars work /> : undefined}
                      top={coding.name}
                      under={coding.state === "running" ? "At work" : coding.state === "done" ? "Ready to see" : "Didn't work"}
                    />
                  )}
                </div>
              )}

              <form onSubmit={send} className="relative">
                <input
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  placeholder={sending ? "One moment…" : `Ask ${name} anything`}
                  aria-label={`Ask ${name} anything`}
                  tabIndex={mode === "expanded" ? 0 : -1}
                  className="h-9 w-full rounded-full bg-surface-2 pl-4 pr-11 text-[13px] text-ink outline-none placeholder:text-ink-3"
                />
                <button type="submit" aria-label="Ask" className="btn primary absolute right-1 top-1 !h-7 !w-7 !p-0" disabled={sending || !input.trim()}>
                  <ArrowUp size={14} weight="bold" />
                </button>
              </form>

              <div className="flex gap-1.5">
                <button className="btn" disabled={busy === "screen"} onClick={readScreen}>
                  {busy === "screen" ? "Looking…" : "Read my screen"}
                </button>
                <button className="btn" disabled={busy === "focus"} onClick={toggleFocus}>
                  {focus?.active ? "End focus" : "Start focus"}
                </button>
                <button className="btn" disabled={busy === "debrief"} onClick={debrief}>
                  {busy === "debrief" ? "Preparing…" : "Sum up my day"}
                </button>
              </div>
            </div>
          </div>

          {/* ── Open: settings ── */}
          <div className={show("settings")}>
            <div className="flex h-full flex-col pb-3 pr-4 pt-3" style={{ paddingLeft: COLUMN }}>
              <div className="mb-1 flex items-center">
                <Ico label="Back" onClick={() => setPage("overview")} className="-ml-1.5">
                  <CaretLeft size={14} weight="bold" />
                </Ico>
                <div className="ml-1 flex gap-0.5" role="group" aria-label="Who's on duty">
                  {PERSONAS.map((p) => (
                    <button key={p.id} className={`seg ${persona.name.toLowerCase() === p.id ? "on" : ""}`} aria-pressed={persona.name.toLowerCase() === p.id} onClick={() => onSwitchPersona(p.id)}>
                      {p.label}
                    </button>
                  ))}
                </div>
                <span className="ml-auto">{foldButton}</span>
              </div>
              <Toggle label="Open when I point at it" on={openOnHover} onClick={toggleOpenOnHover} />
              {standalone && isAlfred && (
                <Toggle
                  label="Come and fetch me when something needs me"
                  on={desktopButler}
                  onClick={() => {
                    if (!toggleDesktopButler()) window.pywebview?.api?.butler_home?.();
                  }}
                />
              )}
              <Toggle label="Listen for unusual sounds" on={earOn} onClick={toggleEar} />
              <div className="mt-auto flex gap-1.5">
                <button className="btn" onClick={handleClose}>
                  {standalone ? "Keep him inside the app" : "Hide the notch"}
                </button>
                {trusted > 0 && (
                  <button className="btn" onClick={() => quick("forget", () => post("/api/approval/forget", {}).then(() => setTrusted(0)))}>
                    Ask me again about {trusted === 1 ? "1 command" : `${trusted} commands`}
                  </button>
                )}
              </div>
            </div>
          </div>

          {/* ── Open: what needs attention ── */}
          <div className={show("health")}>
            <div className="flex h-full flex-col gap-1.5 pb-3 pr-4 pt-3" style={{ paddingLeft: COLUMN }}>
              <div className="flex items-center">
                <Ico label="Back" onClick={() => setPage("overview")} className="-ml-1.5">
                  <CaretLeft size={14} weight="bold" />
                </Ico>
                <p className="say ml-1 flex-1">{failing.length === 1 ? "One thing needs attention" : `${failing.length} things need attention`}</p>
                {foldButton}
              </div>
              <ul className="min-h-0 flex-1 overflow-auto pr-1">
                {failing.map((c) => (
                  <li key={c.id} className="py-1.5 text-[12.5px] leading-snug">
                    <p className="text-ink">{c.label}</p>
                    <p className="text-ink-2">{c.fix || c.detail}</p>
                    {c.id === "calendar" && (
                      <button className="btn mt-1.5" onClick={() => quick("sign-in", () => post("/api/calendar/sign-in", {}).then((r) => r.json()).then((d) => setReply(d.said)))}>
                        Sign in to Google
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          </div>

          {/* ── Open: he asks before doing something ── */}
          <div className={show("approval")}>
            <div className="flex h-full flex-col gap-2.5 pb-4 pr-4 pt-3" style={{ paddingLeft: COLUMN }}>
              <div className="flex items-start gap-2">
                <p className="say line-clamp-2 min-w-0 flex-1 pt-0.5">{approval?.ask ? `May I ${approval.ask}, ${honorific}?` : `May I go ahead, ${honorific}?`}</p>
                {foldButton}
              </div>
              {/* Always the exact call as well: the sentence above is a description of it */}
              <code className="block min-h-0 flex-1 overflow-auto break-all rounded-[10px] bg-surface px-3 py-2 font-mono text-[11.5px] leading-4 text-ink-2">{approval?.summary}</code>
              <div className="flex items-center gap-1.5">
                <button className="btn primary min-w-24" disabled={!!busy} onClick={() => decide("confirm")}>
                  {busy === "confirm" ? "Doing it…" : "Allow"}
                </button>
                <button className="btn min-w-20" disabled={!!busy} onClick={() => decide("cancel")}>
                  Deny
                </button>
                {approval?.can_always && (
                  <button className="btn" disabled={!!busy} title="Allow now and never ask again for this exact command" onClick={() => decide("always")}>
                    {busy === "always" ? "Doing it…" : "Always allow"}
                  </button>
                )}
                <span className={`ml-auto text-[12px] tabular-nums ${approvalLeft <= 15 ? "text-danger" : "text-ink-3"}`}>{clock(approvalLeft)}</span>
              </div>
            </div>
          </div>

          {/* ── The hem ── */}
          <span
            aria-hidden
            className="absolute bottom-0 h-[2px] origin-left bg-accent"
            style={{ left: size.r, right: size.r, opacity: hem > 0 ? 1 : 0, transform: `scaleX(${Math.min(1, hem)})`, transition: mode === "expanded" ? "transform 1s linear, opacity .3s" : "opacity .3s" }}
          />
        </div>
      </div>
    </div>
  );
};

const Ico: React.FC<{ label: string; on?: boolean; className?: string; onClick: () => void; children: React.ReactNode }> = ({ label, on, className = "", onClick, children }) => (
  <button type="button" className={`ico ${on ? "on" : ""} ${className}`} title={label} aria-label={label} onClick={onClick}>
    {children}
  </button>
);

const Toggle: React.FC<{ label: string; on: boolean; onClick: () => void }> = ({ label, on, onClick }) => (
  <button type="button" role="switch" aria-checked={on} className="row" onClick={onClick}>
    {label}
    <span className="sw" />
  </button>
);

const Slot: React.FC<{ mark?: React.ReactNode; top: string; under: string }> = ({ mark, top, under }) => (
  <div className="slot flex-1">
    {mark}
    <div className="min-w-0 leading-tight">
      <p className="truncate text-[12.5px] tabular-nums text-ink">{top}</p>
      <p className="truncate text-[11.5px] text-ink-3">{under}</p>
    </div>
  </div>
);

/** Bars for sound, dots for work */
const Bars: React.FC<{ still?: boolean; work?: boolean }> = ({ still, work }) => {
  const ref = useRef<HTMLSpanElement>(null);
  // Ten steps a second, not a CSS animation: that one kept a CPU core half busy for as long as a song played
  useEffect(() => {
    const bars = [...(ref.current?.children ?? [])] as HTMLElement[];
    const calm = still || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const step = () => {
      const t = calm ? 0 : performance.now() / 1000;
      bars.forEach((b, i) => {
        if (work) b.style.opacity = calm ? "1" : String(0.3 + 0.7 * Math.max(0, Math.sin(t * 5 - i)));
        else b.style.transform = `scaleY(${calm ? 0.3 : 0.3 + 0.7 * Math.abs(Math.sin(t * 4 + i * 1.3) * Math.cos(t * 1.7 + i))})`;
      });
    };
    step();
    if (calm) return;
    const id = window.setInterval(step, 100);
    return () => window.clearInterval(id);
  }, [still, work]);
  return (
    <span ref={ref} className={`bars ${work ? "work" : ""}`} aria-hidden>
      {(work ? [0, 1, 2] : [0, 1, 2, 3]).map((i) => (
        <i key={i} />
      ))}
    </span>
  );
};

/** The one small sign of what is going on, at the right of the closed notch */
const Sign: React.FC<{ activity: Activity | null; thinking: boolean; clock: string }> = ({ activity, thinking, clock }) => {
  switch (activity) {
    case "muted":
      return <SpeakerSlash size={15} weight="fill" className="shrink-0 text-ink-2" />;
    case "voice":
      return <Bars work={thinking} />;
    case "music":
      return <Bars />;
    case "coding":
      return <Bars work />;
    case "meeting":
      return (
        <span className="flex shrink-0 items-center gap-1.5 text-[12px] tabular-nums text-ink">
          <span className="rec" />
          {clock}
        </span>
      );
    case "focus":
      return <span className="shrink-0 text-[12px] tabular-nums text-ink">{clock}</span>;
    case "sentry":
      return <ShieldCheck size={14} weight="fill" className="shrink-0 text-ok" />;
    default:
      return null;
  }
};

export default memo(DynamicIsland);
