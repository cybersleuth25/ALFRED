import React, { memo, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  ArrowsInLineHorizontal,
  ArrowsOutLineHorizontal,
  Bug,
  CaretLeft,
  CaretUp,
  CursorClick,
  Ear,
  EarSlash,
  LockOpen,
  Monitor,
  MoonStars,
  MusicNote,
  Pause,
  Person,
  Play,
  ShieldCheck,
  Timer,
  X,
} from "@phosphor-icons/react";
import ButlerMascot from "./ButlerMascot";
import Core from "../ui/Core";
import type { BotMood } from "../mascot/butlerBot";

// Coucou-style notch for Alfred.
// hidden (only a 240×6 wake strip) → compact 288×32 (peek / live activity) → expanded 640×176.
// The little butler springs between his compact and expanded spots, like Mochi.

type OrbState = "idle" | "listening" | "processing" | "speaking";
type Mode = "hidden" | "compact" | "expanded";
type View = "overview" | "approval" | "health";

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
  /** Alfred's sentence is frozen mid-word; the notch shows a resume button instead of pause */
  paused?: boolean;
  onTogglePause?: () => void;
  /** Live focus / meeting state from the event stream, so the notch reacts at once instead of on its next poll */
  focusState?: { active: boolean; phase: string; remaining: number } | null;
  meetingState?: { active: boolean; elapsed_seconds: number; title?: string } | null;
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

interface HealthCheck {
  id: string;
  label: string;
  ok: boolean;
  detail?: string;
  fix?: string;
}

interface Health {
  ok: boolean;
  checks: HealthCheck[];
}

// Live activities, most relevant first; the compact notch only has room for the top one
type Activity =
  | { kind: "approval" }
  | { kind: "voice" }
  | { kind: "meeting"; elapsed: number }
  | { kind: "focus"; remaining: number; frac: number; phase: string }
  | { kind: "music"; frac: number }
  | { kind: "sentry" }
  | { kind: "git"; changes: number };
const ACTIVITY_W: Record<Activity["kind"], number> = { approval: 58, voice: 22, meeting: 50, focus: 56, music: 44, sentry: 14, git: 30 };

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
const EXPANDED = { w: 640, h: 176, r: 22 };
const HIDDEN = { w: 184, h: 0, r: 14 };
const BOT_CANVAS = 100; // drawn once at this size, then scaled
const BOT_SPOT = {
  hidden: { cx: 46, cy: 16, d: 6 },
  compact: { cx: 24, cy: 16, d: 22 },
  capsule: { cx: 26, cy: 16, d: 22 },
  expanded: { cx: 70, cy: 92, d: 60 },
};
const SPRING = "cubic-bezier(0.3, 1.25, 0.4, 1)";
const SETTLE = "cubic-bezier(0.4, 0, 0.2, 1)";
const PERSONAS = [
  { id: "alfred", label: "Alfred", col: "#cfa85e" },
  { id: "jarvis", label: "Jarvis", col: "#72c6d9" },
  { id: "friday", label: "Friday", col: "#ec6a79" },
];

const CSS = `
.ci { --dim:var(--ink-2); --dim3:var(--ink-3); --card:var(--surface); --flat:var(--bg-sunken); font-family: "Geist Variable", system-ui, "Segoe UI Variable Text", "Segoe UI", sans-serif; }
.ci .view { position:absolute; inset:0; opacity:0; transform: translateY(-4px) scale(.985); transition: opacity .16s ease-in, transform .16s ease-in; pointer-events:none; }
.ci .view.on { opacity:1; transform:none; transition: opacity .3s ease-out .16s, transform .3s ${SPRING} .16s; pointer-events:auto; }
.ci .pill { height:28px; border-radius:999px; background:var(--flat); border:1px solid var(--line-strong); color:var(--ink); font:500 11px/1 "Geist Variable",system-ui,"Segoe UI",sans-serif; padding:0 9px; display:inline-flex; align-items:center; gap:5px; transition: transform .2s ${SPRING}, background .18s, border-color .18s; white-space:nowrap; }
.ci .pill:hover { background:var(--surface-2); border-color:color-mix(in oklab, var(--accent) 45%, transparent); transform: translateY(-1px); }
.ci .pill:active { transform: scale(.96); }
.ci .pill.primary { background:var(--accent); border-color:transparent; color:var(--accent-ink); }
.ci .round { width:22px; height:22px; border-radius:999px; background:var(--flat); border:1px solid rgba(255,255,255,.12); color:var(--dim3); display:grid; place-items:center; font-size:11px; }
.ci .round:hover { color:var(--ink); }
.ci .round.on, .ci .pill.on { color:var(--accent); border-color: color-mix(in oklab, var(--accent) 55%, transparent); }
.ci .pill:disabled { opacity:.55; pointer-events:none; }
@keyframes ci-eq { 0%,100% { transform: scaleY(.3) } 50% { transform: scaleY(1) } }
@keyframes ci-rec { 0%,100% { opacity:1 } 50% { opacity:.3 } }
.ci .rec { animation: ci-rec 1.6s ease-in-out infinite; }
.ci .chip { height:22px; border-radius:999px; background:var(--flat); border:1px solid rgba(255,255,255,.12); color:var(--dim); font:500 10.5px/1 system-ui,"Segoe UI",sans-serif; padding:0 8px; display:inline-flex; align-items:center; gap:5px; white-space:nowrap; }
.ci button.chip:hover { border-color:rgba(255,255,255,.24); color:var(--ink); }
.ci .eq i { display:block; width:2.5px; height:12px; border-radius:2px; animation: ci-eq .8s ease-in-out infinite; transform-origin:center; }
`;

const clock = (sec: number) => `${Math.floor(sec / 60)}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;

const greeting = (h: string) => {
  const hr = new Date().getHours();
  return `${hr < 5 ? "Up late" : hr < 12 ? "Good morning" : hr < 18 ? "Good afternoon" : "Good evening"}, ${h}.`;
};

export const DynamicIsland: React.FC<DynamicIslandProps> = ({
  orbState,
  persona,
  latestTranscript = "",
  onSwitchPersona,
  sentryActive = false,
  approval = null,
  alert = null,
  paused = false,
  onTogglePause,
  focusState = null,
  meetingState = null,
  onApprovalExpire,
  standalone = false,
  onClose,
}) => {
  const [hovered, setHovered] = useState(false);
  const [open, setOpen] = useState(false);
  // Summary of the approval whose card is unfolded (null: folded, or the butler went to fetch you)
  const [approvalCard, setApprovalCard] = useState<string | null>(null);
  const [recentCaption, setRecentCaption] = useState(false);
  const [finished, setFinished] = useState(false);
  const [sleepy, setSleepy] = useState(false);
  const [focus, setFocus] = useState<FocusState | null>(null);
  const [music, setMusic] = useState<NowPlaying | null>(null);
  const [focusTotal, setFocusTotal] = useState({ phase: "", total: 0 });
  const [meeting, setMeeting] = useState<MeetingStatus | null>(null);
  const [gitChanges, setGitChanges] = useState(0);
  const [health, setHealth] = useState<Health | null>(null); // null: no /api/health, pill hidden
  const [healthOpen, setHealthOpen] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [peek, setPeek] = useState<string | null>(null);
  const [butlerOut, setButlerOut] = useState(false);
  const [earOn, setEarOn] = useState(false);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [reply, setReply] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const rootRef = useRef<HTMLDivElement>(null);
  const islandRef = useRef<HTMLDivElement>(null);
  const textMeasureRef = useRef<HTMLSpanElement>(null);
  const [measuredTextWidth, setMeasuredTextWidth] = useState(110);
  const [idleCapsule, setIdleCapsule] = useState<boolean>(() => {
    try {
      return localStorage.getItem("alfred_notch_idle_capsule") === "true";
    } catch {
      return false;
    }
  });

  // Open on hover (Coucou's "Open on hover"): resting on the notch opens it; it folds
  // shortly after the pointer leaves unless you clicked inside.
  const [openOnHover, setOpenOnHover] = useState<boolean>(() => {
    try {
      return localStorage.getItem("alfred_notch_open_on_hover") === "true";
    } catch {
      return false;
    }
  });
  const hoverOpened = useRef(false);
  const [trusted, setTrusted] = useState(0);
  const toggleOpenOnHover = () => {
    setOpenOnHover((prev) => {
      try {
        localStorage.setItem("alfred_notch_open_on_hover", String(!prev));
      } catch {
        // storage unavailable; setting lasts for this session
      }
      return !prev;
    });
  };

  // Desktop butler (desktop window only): he steps out of the notch when something needs you
  const [desktopButler, setDesktopButler] = useState<boolean>(() => {
    try {
      return localStorage.getItem("alfred_notch_desktop_butler") !== "false";
    } catch {
      return true;
    }
  });
  const toggleDesktopButler = () => {
    const next = !desktopButler;
    setDesktopButler(next);
    try {
      localStorage.setItem("alfred_notch_desktop_butler", String(next));
    } catch {
      // storage unavailable; setting lasts for this session
    }
    if (!next) window.pywebview?.api?.butler_home?.();
  };

  const toggleIdleCapsule = () => {
    setIdleCapsule((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("alfred_notch_idle_capsule", String(next));
      } catch {
        // storage unavailable (private mode); the toggle still works for this session
      }
      return next;
    });
  };

  const leaveTimer = useRef<number | undefined>(undefined);
  const [approvalDeadline, setApprovalDeadline] = useState(0);
  const lastShape = useRef("");
  const prevOrb = useRef(orbState);

  const accent = persona.color || "#d4a956";
  const honorific = persona.name === "friday" ? "boss" : "sir";
  // Alfred is a butler and keeps his mascot; Jarvis and Friday are the core itself
  const isAlfred = persona.name.toLowerCase() === "alfred";

  const handleClose = () => {
    if (standalone && window.pywebview?.api?.close) {
      window.pywebview.api.close();
    } else if (standalone) {
      window.close();
    }
    onClose?.();
  };

  // ── Live clocks (ticked locally between polls) ──
  const since = (at: number) => Math.max(0, (now - at) / 1000);
  const focusLeft = focus?.active ? Math.max(0, Math.round(focus.remaining - since(focus.at))) : 0;
  const focusClock = focus?.active ? clock(focusLeft) : "";
  const musicDur = music?.duration_ms ?? 0;
  const musicPos = music && musicDur ? Math.min(musicDur, (music.progress_ms ?? 0) + (music.playing ? since(music.at) * 1000 : 0)) : 0;
  const meetingElapsed = meeting?.active ? Math.round(meeting.elapsed_seconds + since(meeting.at)) : 0;
  const failing = health ? health.checks.filter((c) => !c.ok) : [];
  const approvalKey = approval ? approval.id ?? approval.summary : null;
  const approvalLeft = approval && approvalDeadline ? Math.max(0, Math.round((approvalDeadline - now) / 1000)) : approval?.expires_in ?? 0;

  const activities: Activity[] = [];
  if (approval) activities.push({ kind: "approval" });
  if (orbState !== "idle") activities.push({ kind: "voice" });
  if (meeting?.active) activities.push({ kind: "meeting", elapsed: meetingElapsed });
  if (focus?.active)
    activities.push({ kind: "focus", remaining: focusLeft, phase: focus.phase, frac: focusTotal.total ? 1 - focusLeft / focusTotal.total : 0 });
  if (music?.playing) activities.push({ kind: "music", frac: musicDur ? musicPos / musicDur : 0 });
  if (sentryActive) activities.push({ kind: "sentry" });
  if (gitChanges > 0) activities.push({ kind: "git", changes: gitChanges });
  const topActivity = activities[0];
  const hasChips = !!(meeting?.active || focus?.active || music?.playing || gitChanges > 0 || failing.length > 0);

  const caption =
    reply ??
    peek ??
    (orbState === "listening"
      ? `Listening, ${honorific}…`
      : orbState === "processing"
      ? "One moment…"
      : latestTranscript && (recentCaption || orbState === "speaking")
      ? latestTranscript
      : music?.playing
      ? `${music.song}, ${music.artist}`
      : approval
      ? "Something needs your approval."
      : greeting(honorific));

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
  const live = orbState !== "idle" || recentCaption || !!peek || !!focus?.active || !!music?.playing || !!meeting?.active || finished;
  const showApproval = !!approval && approvalCard === approval.summary;
  const mode: Mode = open || showApproval ? "expanded" : hovered || live || approval ? "compact" : "hidden";
  const view: View = approval && (showApproval || open) ? "approval" : healthOpen && failing.length ? "health" : "overview";

  // Flexible width: wraps content snugly instead of a rigid 288px box
  const isCapsule =
    idleCapsule && mode === "compact" && !hovered && orbState === "idle" && !recentCaption && !peek && !music?.playing && !approval && !focus?.active && !meeting?.active;
  const compactWidth = isCapsule
    ? 52
    : Math.max(Math.min(160, maxCompact), Math.min(maxCompact, measuredTextWidth + 48 + (topActivity ? ACTIVITY_W[topActivity.kind] + 8 : 0) + (failing.length ? 12 : 0) + 36));
  const compactRadius = isCapsule ? 16 : 14;

  const size =
    mode === "expanded"
      ? EXPANDED
      : mode === "compact"
      ? { w: compactWidth, h: 32, r: compactRadius }
      : HIDDEN;

  const spot =
    mode === "expanded" && view === "approval"
      ? { cx: 64, cy: 92, d: 56 }
      : mode === "expanded"
      ? BOT_SPOT.expanded
      : mode === "compact"
      ? isCapsule
        ? BOT_SPOT.capsule
        : BOT_SPOT.compact
      : BOT_SPOT.hidden;

  const mood: BotMood = approval
    ? "approval"
    : finished
    ? "finished"
    : orbState === "listening"
    ? "listening"
    : orbState === "processing"
    ? "thinking"
    : orbState === "speaking"
    ? "talking"
    : sleepy && !hovered && !open
    ? "sleeping"
    : "idle";

  // ── Background polling ──
  const applyFocus = useCallback((f: Omit<FocusState, "at"> | null) => {
    if (!f || typeof f.remaining !== "number") return;
    setFocus({ ...f, at: Date.now() });
    // The API gives only what's left, so the longest we've seen this phase stands in for its length
    setFocusTotal((prev) => (prev.phase !== f.phase || f.remaining > prev.total ? { phase: f.phase, total: f.remaining } : prev));
  }, []);

  useEffect(() => {
    const poll = async () => {
      const get = (u: string) => fetch(u).then((r) => (r.ok ? r.json() : null)).catch(() => null);
      const [f, s, a, m] = await Promise.all([get("/api/focus/status"), get("/api/spotify/now_playing"), get("/api/acoustic/status"), get("/api/meeting/status")]);
      const at = Date.now();
      applyFocus(f);
      setMusic(s && s.song ? { ...s, at } : null);
      if (a) setEarOn(!!a.active);
      setMeeting(m && typeof m.active === "boolean" ? { ...m, at } : null);
      setNow(at);
    };
    poll();
    const id = window.setInterval(poll, 6000);
    return () => window.clearInterval(id);
  }, [applyFocus]);

  // Slower checks: house health (pill hidden if the endpoint doesn't exist) and uncommitted JARVIS changes
  useEffect(() => {
    const poll = async () => {
      const [h, g] = await Promise.all([
        fetch("/api/health")
          .then((r) => (r.status === 404 ? null : r.json()))
          .catch(() => undefined),
        fetch("/api/developer/git_status")
          .then((r) => (r.ok ? r.json() : null))
          .catch(() => null),
      ]);
      if (h === null) setHealth(null);
      else if (h && Array.isArray(h.checks)) setHealth(h);
      if (g && typeof g.status === "string") {
        const n = /\((\d+) changed files?\)/.exec(g.status);
        setGitChanges(n ? Number(n[1]) : 0);
      }
    };
    poll();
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

  // ── New caption peeks for a few seconds ──
  useEffect(() => {
    if (!latestTranscript) return;
    setRecentCaption(true);
    setReply(null);
    const id = window.setTimeout(() => setRecentCaption(false), 5000);
    return () => window.clearTimeout(id);
  }, [latestTranscript]);

  // ── Finished speaking → happy roll ──
  useEffect(() => {
    const was = prevOrb.current;
    prevOrb.current = orbState;
    if (was === "speaking" && orbState === "idle") {
      setFinished(true);
      const id = window.setTimeout(() => setFinished(false), 1600);
      return () => window.clearTimeout(id);
    }
  }, [orbState]);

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
    setPeek(reminder ? `Reminder: ${alert.text}` : alert.text);
    setReply(null);
    stepOut(alert.kind);
    const id = window.setTimeout(() => setPeek(null), reminder ? 12_000 : 7000);
    return () => window.clearTimeout(id);
  }, [alert?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  // ── Close: Esc, click outside, window blur (desktop) ──
  const close = useCallback(() => {
    setOpen(false);
    setHealthOpen(false);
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
    if (!standalone) return;
    let raf = 0;
    const tick = () => {
      raf = requestAnimationFrame(tick);
      const el = islandRef.current;
      const api = window.pywebview?.api;
      if (!el || !api?.set_shape) return;
      const r = el.getBoundingClientRect();
      const radius = parseFloat(getComputedStyle(el).borderBottomLeftRadius) || 0;
      // This runs every frame; the call into Python is only worth making while the notch is moving
      const shape = [r.left, r.top, r.width, r.height, radius].map((v) => Math.round(v * 2) / 2).join(",");
      if (shape === lastShape.current) return;
      lastShape.current = shape;
      api.set_shape(r.left, r.top, r.width, r.height, radius, r.height < 2);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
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
    if (mode !== "expanded") return;
    fetch("/api/approval")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setTrusted(d?.trusted ?? 0))
      .catch(() => undefined);
  }, [mode, approval]);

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
    if (busy) return; // one at a time: a second click on Debrief would start it speaking again
    setBusy(key);
    try {
      await fn();
    } catch {
      setReply("That didn't go through.");
    } finally {
      setBusy(null);
    }
  };

  // Bot transform: canvas is BOT_CANVAS px; the drawn body is ~60% of it
  const botScale = spot.d / (isAlfred ? 0.6 : 0.92) / BOT_CANVAS;
  const glowSize = spot.d * 2.2;
  const screen = (mode: string) =>
    post("/api/screen/copilot", { query: "Analyze my screen for actionable assistance", mode })
      .then((r) => r.json())
      .then((d) => setReply(d.analysis ? String(d.analysis).slice(0, 220) : null));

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
      <span
        ref={textMeasureRef}
        className="invisible absolute -top-[9999px] left-0 pointer-events-none whitespace-nowrap text-[12px] font-normal tracking-tight"
        aria-hidden
      >
        {caption}
      </span>

      {/* Wake strip: the only hit area while hidden */}
      <div className="absolute top-0 left-1/2 -translate-x-1/2" style={{ width: 240, height: 6 }} />

      {/* Island */}
      <div
        ref={islandRef}
        className="group relative mx-auto border-x border-b border-line-strong bg-sunken shadow-[0_10px_34px_rgba(0,0,0,0.55),inset_0_-1px_0_color-mix(in_oklab,var(--accent)_22%,transparent)]"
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
          {/* ── Compact ── */}
          <div className={`view ${mode === "compact" ? "on" : ""}`}>
            <div
              className={`h-full flex items-center gap-2 pl-[44px] pr-2.5 transition-opacity duration-200 ${
                isCapsule ? "opacity-0 pointer-events-none" : "opacity-100"
              }`}
            >
              <p className="flex-1 min-w-0 truncate text-[12px] tracking-tight" style={{ color: "var(--dim)" }}>
                {caption}
              </p>
              {topActivity && <CompactActivity activity={topActivity} orbState={orbState} accent={accent} />}
              {failing.length > 0 && (
                <span
                  className="w-[6px] h-[6px] rounded-full bg-amber-400 shrink-0"
                  title={`${failing.length} health issue${failing.length === 1 ? "" : "s"}`}
                />
              )}
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  handleClose();
                }}
                className="w-4 h-4 rounded-full flex items-center justify-center text-zinc-400 hover:text-white hover:bg-white/15 transition-all opacity-0 group-hover:opacity-100 shrink-0 text-[10px]"
                title="Hide the notch"
              >
                <X size={11} weight="bold" />
              </button>
            </div>
          </div>

          {/* ── Expanded: overview ── */}
          <div className={`view ${mode === "expanded" && view === "overview" ? "on" : ""}`}>
            <div className="h-full flex flex-col gap-2 pl-[140px] pr-4 pt-3 pb-3.5">
              <div className="flex items-center gap-2 h-5">
                <span className="text-[13px] font-semibold" style={{ color: "var(--ink)" }}>{persona.display_name}</span>
                <span className="text-[11.5px] first-letter:uppercase inline-block" style={{ color: accent }}>{mood === "talking" ? "speaking" : mood}</span>
                <div className="ml-auto flex items-center gap-1.5">
                  {sentryActive && <ShieldCheck size={13} weight="fill" className="text-ok" aria-label="Sentry is watching" />}
                  {onTogglePause && (orbState === "speaking" || paused) && (
                    <button
                      className={`round ${paused ? "on" : ""}`}
                      title={paused ? "Resume speaking" : "Pause speaking"}
                      aria-label={paused ? "Resume speaking" : "Pause speaking"}
                      onClick={(e) => {
                        e.stopPropagation();
                        onTogglePause();
                      }}
                    >
                      {paused ? <Play size={10} weight="fill" /> : <Pause size={10} weight="fill" />}
                    </button>
                  )}
                  {PERSONAS.map((p) => (
                    <button
                      key={p.id}
                      title={p.label}
                      onClick={() => onSwitchPersona(p.id)}
                      className="w-3 h-3 rounded-full transition-transform hover:scale-125"
                      style={{ background: p.col, boxShadow: persona.name === p.id ? `0 0 0 2px #000, 0 0 0 3.5px ${p.col}` : "none", opacity: persona.name === p.id ? 1 : 0.45 }}
                    />
                  ))}
                  {trusted > 0 && (
                    <button
                      className="round ml-1 !w-auto px-2 text-[10px]"
                      title={`${trusted} command(s) trusted with "Always". Click to forget them`}
                      onClick={(e) => {
                        e.stopPropagation();
                        post("/api/approval/forget", {}).then(() => setTrusted(0));
                      }}
                    >
                      <LockOpen size={11} /> {trusted}
                    </button>
                  )}
                  <button
                    className={`round ml-1 ${openOnHover ? "on" : ""}`}
                    title={openOnHover ? "Opens on hover (click to require a click)" : "Opens on click (click to open on hover)"}
                    onClick={(e) => {
                      e.stopPropagation();
                      toggleOpenOnHover();
                    }}
                  >
                    <CursorClick size={12} weight={openOnHover ? "fill" : "regular"} />
                  </button>
                  {standalone && isAlfred && (
                    <button
                      className={`round ml-1 ${desktopButler ? "!border-amber-200/40" : "grayscale opacity-50"}`}
                      title={
                        desktopButler
                          ? "The butler steps out onto the desktop for approvals and alerts (click to keep him in)"
                          : "The butler stays in the notch (click to let him step out for approvals and alerts)"
                      }
                      onClick={(e) => {
                        e.stopPropagation();
                        toggleDesktopButler();
                      }}
                    >
                      <Person size={12} weight="fill" />
                    </button>
                  )}
                  <button
                    className="round ml-1 hover:!text-rose-400 hover:!border-rose-400/40"
                    title="Hide the notch"
                    onClick={(e) => {
                      e.stopPropagation();
                      handleClose();
                    }}
                  >
                    <X size={11} weight="bold" />
                  </button>
                  <button className="round ml-0.5" title="Fold (Esc)" onClick={(e) => { e.stopPropagation(); fold(); }}><CaretUp size={11} weight="bold" /></button>
                </div>
              </div>

              {hasChips ? (
                <>
                  <p className="text-[12.5px] leading-[17px] truncate" style={{ color: "var(--ink)" }}>{caption}</p>
                  <div className="flex items-center gap-1.5 h-[22px] -mt-0.5 overflow-hidden">
                    {meeting?.active && (
                      <span className="chip" title={meeting.title ? `Recording: ${meeting.title}` : "Meeting notes are recording"}>
                        <span className="rec w-[7px] h-[7px] rounded-full bg-rose-500" />
                        <span className="tabular-nums text-rose-200">{clock(meetingElapsed)}</span>
                      </span>
                    )}
                    {focus?.active && (
                      <span className="chip" title={`Focus: ${focus.phase}`}>
                        <FocusRing frac={focusTotal.total ? 1 - focusLeft / focusTotal.total : 0} color={focus.phase === "focus" ? accent : "var(--ok)"} />
                        <span className="tabular-nums" style={{ color: "var(--ink)" }}>{focusClock}</span>
                      </span>
                    )}
                    {music?.playing && (
                      <span className="chip min-w-0" title={`${music.song}, ${music.artist}`}>
                        <MusicNote size={11} weight="fill" style={{ color: accent }} />
                        <span className="truncate max-w-[130px]">{music.song}</span>
                        {musicDur > 0 && (
                          <>
                            <ProgressLine frac={musicPos / musicDur} color={accent} width={46} />
                            <span className="tabular-nums" style={{ color: "var(--dim3)" }}>{clock(musicPos / 1000)}</span>
                          </>
                        )}
                      </span>
                    )}
                    {gitChanges > 0 && (
                      <span className="chip" title={`${gitChanges} uncommitted change${gitChanges === 1 ? "" : "s"} in JARVIS`} style={{ fontFamily: '"Cascadia Mono", Consolas, monospace' }}>
                        ± {gitChanges}
                      </span>
                    )}
                    {failing.length > 0 && (
                      <button
                        className="chip !text-amber-200 !border-amber-300/40 ml-auto"
                        onClick={(e) => {
                          e.stopPropagation();
                          setHealthOpen(true);
                        }}
                      >
                        <span className="w-[6px] h-[6px] rounded-full bg-amber-400" />
                        {failing.length} issue{failing.length === 1 ? "" : "s"}
                      </button>
                    )}
                  </div>
                </>
              ) : (
                <p className="text-[12.5px] leading-[17px] line-clamp-2 min-h-[34px]" style={{ color: "var(--ink)" }}>{caption}</p>
              )}

              <form onSubmit={send} className="flex items-center gap-1.5">
                <input
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  placeholder={`Ask ${persona.display_name}…`}
                  className="flex-1 h-8 px-3.5 rounded-full outline-none text-[12.5px] placeholder:text-ink-3 focus:border-[color-mix(in_oklab,var(--accent)_55%,transparent)]"
                  style={{ background: "var(--flat)", border: "1px solid var(--line-strong)", color: "var(--ink)" }}
                />
                <button type="submit" className="pill primary" style={{ height: 32 }} disabled={sending || !input.trim()}>
                  {sending ? "…" : "Ask"}
                </button>
              </form>

              <div className="flex items-center gap-1 overflow-hidden">
                <button
                  type="button"
                  className={`pill ${idleCapsule ? "on" : ""}`}
                  onClick={toggleIdleCapsule}
                  title={idleCapsule ? "Shrinks to a dot when nothing is happening (click to always show text)" : "Always shows text (click to shrink to a dot when nothing is happening)"}
                >
                  {idleCapsule ? <ArrowsInLineHorizontal size={13} /> : <ArrowsOutLineHorizontal size={13} />}
                  {idleCapsule ? "Capsule" : "Fit text"}
                </button>
                <button className="pill" onClick={() => quick("screen", () => screen("general"))}>
                  <Monitor size={13} />
                  {busy === "screen" ? "Looking…" : "Screen"}
                </button>
                <button className="pill" onClick={() => quick("debug", () => screen("debug"))}>
                  <Bug size={13} />
                  {busy === "debug" ? "Reading…" : "Debug"}
                </button>
                <button className="pill" onClick={() => quick("ear", () => post("/api/acoustic/toggle", { enabled: !earOn }).then((r) => r.json()).then((d) => setEarOn(!!d.active)))}>
                  {earOn ? <Ear size={13} weight="fill" /> : <EarSlash size={13} />}
                  {earOn ? "Ear on" : "Ear"}
                </button>
                <button className="pill" onClick={() => quick("focus", () => post("/api/focus/toggle", { action: "toggle" }).then(() => fetch("/api/focus/status")).then((r) => r.json()).then(applyFocus))}>
                  <Timer size={13} />
                  {focus?.active ? focusClock : "Focus"}
                </button>
                <button className="pill" onClick={() => quick("debrief", () => post("/api/debrief/run", { speak: true }).then((r) => r.json()).then((d) => setReply(d.spoken_text ?? "Debrief delivered.")))}>
                  <MoonStars size={13} />
                  {busy === "debrief" ? "Preparing…" : "Debrief"}
                </button>
              </div>
            </div>
          </div>

          {/* ── Expanded: health issues ── */}
          <div className={`view ${mode === "expanded" && view === "health" ? "on" : ""}`}>
            <div className="h-full flex flex-col gap-2 pl-[140px] pr-4 pt-3 pb-3">
              <div className="flex items-center gap-2 h-5">
                <button className="round" title="Back" onClick={(e) => { e.stopPropagation(); setHealthOpen(false); }}><CaretLeft size={11} weight="bold" /></button>
                <span className="text-[13px] font-semibold" style={{ color: "var(--ink)" }}>House checks</span>
                <span className="text-[11.5px] text-amber-300">
                  {failing.length} issue{failing.length === 1 ? "" : "s"}
                </span>
                <button className="round ml-auto" title="Fold (Esc)" onClick={(e) => { e.stopPropagation(); fold(); }}><CaretUp size={11} weight="bold" /></button>
              </div>
              <ul className="flex-1 min-h-0 overflow-auto flex flex-col gap-1.5 pr-1">
                {failing.map((c) => (
                  <li key={c.id} className="rounded-xl px-3 py-1.5" style={{ background: "var(--card)", border: "1px solid rgba(255,255,255,.08)" }}>
                    <p className="text-[12px] leading-4 truncate">
                      <span className="inline-block w-[6px] h-[6px] rounded-full bg-amber-400 mr-1.5 align-middle" />
                      <span className="font-semibold" style={{ color: "var(--ink)" }}>{c.label}</span>
                      {c.detail && <span style={{ color: "var(--dim)" }}>: {c.detail}</span>}
                    </p>
                    {c.fix && (
                      <p className="text-[11px] leading-4 truncate pl-3" style={{ color: accent }} title={c.fix}>
                        Fix: {c.fix}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          </div>

          {/* ── Expanded: approval card ── */}
          <div className={`view ${mode === "expanded" && view === "approval" ? "on" : ""}`}>
            <div className="h-full flex flex-col justify-center gap-2.5 pl-[132px] pr-4 py-3.5">
              <div className="flex items-center gap-2">
                <span className="text-[13px] font-semibold" style={{ color: "var(--ink)" }}>May I proceed, {honorific}?</span>
                <span className="ml-auto text-[10.5px] tabular-nums" style={{ color: approvalLeft <= 15 ? "#fca5a5" : "var(--dim3)" }}>{approvalLeft}s</span>
                <button
                  className="round hover:!text-rose-400 hover:!border-rose-400/40"
                  title="Hide the notch"
                  onClick={(e) => {
                    e.stopPropagation();
                    handleClose();
                  }}
                >
                  <X size={11} weight="bold" />
                </button>
                <button className="round" title="Fold (Esc)" onClick={(e) => { e.stopPropagation(); fold(); }}><CaretUp size={11} weight="bold" /></button>
              </div>
              <code
                className="block text-[11.5px] leading-4 rounded-xl px-3 py-2 max-h-[52px] overflow-auto break-all"
                style={{ background: "var(--card)", border: "1px solid rgba(255,255,255,.08)", color: "#e4e6ea", fontFamily: '"Cascadia Mono", Consolas, monospace' }}
              >
                {approval?.summary}
              </code>
              <div className="flex gap-1.5">
                <button className="pill primary flex-1 justify-center" disabled={!!busy} onClick={() => decide("confirm")}>
                  {busy === "confirm" ? "Running…" : "Allow"}
                </button>
                {approval?.can_always && (
                  <button
                    className="pill justify-center"
                    disabled={!!busy}
                    title="Allow now and never ask again for this exact command"
                    onClick={() => decide("always")}
                  >
                    {busy === "always" ? "Running…" : "Always"}
                  </button>
                )}
                <button className="pill flex-1 justify-center" disabled={!!busy} onClick={() => decide("cancel")}>
                  Deny
                </button>
              </div>
            </div>
          </div>
        </div>

        {/* Mood glow behind the butler (expanded only) */}
        <div
          aria-hidden
          className="absolute rounded-full pointer-events-none"
          style={{
            left: spot.cx - glowSize / 2,
            top: spot.cy - glowSize / 2,
            width: glowSize,
            height: glowSize,
            background: `radial-gradient(circle, ${mood === "approval" ? "#f5a524" : accent}55 0%, transparent 62%)`,
            filter: "blur(6px)",
            opacity: mode === "expanded" ? 0.8 : 0,
            transition: `opacity .4s ease-in-out, left .5s ${SPRING}, top .5s ${SPRING}, width .5s ${SPRING}, height .5s ${SPRING}`,
          }}
        />

        {/* The butler: one canvas that springs between spots */}
        <div
          className="absolute left-0 top-0"
          style={{
            width: BOT_CANVAS,
            height: BOT_CANVAS,
            transformOrigin: "50% 50%",
            transform: `translate(${spot.cx - BOT_CANVAS / 2}px, ${spot.cy - BOT_CANVAS / 2}px) scale(${botScale})`,
            opacity: mode === "hidden" || butlerOut ? 0 : 1,
            transition: `transform .55s ${SPRING}, opacity .25s ease`,
          }}
          onClick={(e) => e.stopPropagation()}
        >
          {isAlfred ? (
            <ButlerMascot mood={mood} size={BOT_CANVAS} accent={accent} interactive={mode !== "hidden"} onClick={() => mode === "compact" && setOpen(true)} />
          ) : (
            <button
              type="button"
              aria-label={`Open ${persona.display_name}`}
              tabIndex={mode === "hidden" ? -1 : 0}
              className="block h-full w-full rounded-full"
              onClick={() => mode === "compact" && setOpen(true)}
            >
              <Core state={orbState} halted={false} paused={paused} connected color={accent} compact asleep={mode === "hidden"} />
            </button>
          )}
        </div>
      </div>
    </div>
  );
};

// A thin hand-inked progress line (Spotify)
const ProgressLine: React.FC<{ frac: number; color: string; width: number }> = ({ frac, color, width }) => (
  <svg width={width} height={6} viewBox={`0 0 ${width} 6`} className="shrink-0" aria-hidden>
    <path d={`M1.5 3.2 Q ${width / 2} 2.4 ${width - 1.5} 3`} stroke="rgba(255,255,255,.18)" strokeWidth={2} strokeLinecap="round" fill="none" />
    <path
      d={`M1.5 3.2 Q ${width / 2} 2.4 ${width - 1.5} 3`}
      stroke={color}
      strokeWidth={2.2}
      strokeLinecap="round"
      fill="none"
      pathLength={1}
      strokeDasharray={`${Math.max(0.001, Math.min(1, frac))} 1`}
    />
  </svg>
);

// Focus-timer ring: fills as the phase runs down
const FocusRing: React.FC<{ frac: number; color: string; size?: number }> = ({ frac, color, size = 13 }) => (
  <svg width={size} height={size} viewBox="0 0 14 14" className="shrink-0 -rotate-90" aria-hidden>
    <circle cx={7} cy={7} r={5.2} stroke="rgba(255,255,255,.16)" strokeWidth={2} fill="none" />
    <circle
      cx={7}
      cy={7}
      r={5.2}
      stroke={color}
      strokeWidth={2.2}
      strokeLinecap="round"
      fill="none"
      pathLength={1}
      strokeDasharray={`${Math.max(0.001, Math.min(1, frac))} 1`}
    />
  </svg>
);

const CompactActivity: React.FC<{ activity: Activity; orbState: OrbState; accent: string }> = ({ activity, orbState, accent }) => {
  switch (activity.kind) {
    case "approval":
      return <span className="text-[10.5px] font-semibold text-amber-300 shrink-0">Approve?</span>;
    case "voice":
      if (orbState === "processing")
        return <span className="w-3 h-3 rounded-full border-[1.5px] animate-spin shrink-0" style={{ borderColor: accent, borderTopColor: "transparent" }} />;
      return (
        <span className="eq flex items-center gap-[2.5px] shrink-0">
          {[0, 1, 2, 3].map((i) => (
            <i key={i} style={{ background: accent, opacity: orbState === "listening" ? 0.7 : 1, animationDelay: `${i * 0.13}s` }} />
          ))}
        </span>
      );
    case "meeting":
      return (
        <span className="flex items-center gap-1.5 shrink-0" title="Meeting notes are recording">
          <span className="rec w-[7px] h-[7px] rounded-full bg-rose-500" />
          <span className="text-[10.5px] tabular-nums text-rose-200">{clock(activity.elapsed)}</span>
        </span>
      );
    case "focus":
      return (
        <span className="flex items-center gap-1.5 shrink-0" title={`Focus: ${activity.phase}`}>
          <FocusRing frac={activity.frac} color={activity.phase === "focus" ? accent : "var(--ok)"} />
          <span className="text-[10.5px] tabular-nums" style={{ color: "var(--ink)" }}>{clock(activity.remaining)}</span>
        </span>
      );
    case "music":
      return <ProgressLine frac={activity.frac} color={accent} width={40} />;
    case "sentry":
      return <ShieldCheck size={13} weight="fill" className="shrink-0 text-ok" />;
    case "git":
      return (
        <span className="text-[10.5px] shrink-0" style={{ color: "var(--dim)", fontFamily: '"Cascadia Mono", Consolas, monospace' }} title="Uncommitted changes in JARVIS">
          ±{activity.changes}
        </span>
      );
  }
};

export default memo(DynamicIsland);
