import { useCallback, useEffect, useRef, useState } from 'react';
import type { NotchAlert, PendingApproval } from '../components/DynamicIsland';
import type { TrackedSubject } from '../components/SentryDashboard';

export type OrbState = 'idle' | 'listening' | 'processing' | 'speaking';

export interface TranscriptLine {
  id: number;
  author: string;
  text: string;
  at: number;
}

export interface Persona {
  name: string;
  display_name: string;
  color: string;
  secondary_color?: string;
}

export interface NowPlaying {
  song: string;
  artist: string;
  playing: boolean;
}

export interface FocusState {
  active: boolean;
  phase: string;
  remaining: number;
  cycle: number;
  distractions: number;
  session_id: number | null;
  session_start: number;
  daily_goal: number;
  daily_progress: number;
  streak: number;
}

export interface SentryState {
  active: boolean;
  threat_level: string;
  threat_score: number;
  persons: number;
  hidden: boolean;
  gesture: string;
  emotion: string;
  face_x?: number;
  face_y?: number;
  unseen_incidents?: string[];
  tracked_subjects?: TrackedSubject[];
}

export interface AcousticStatus {
  active?: boolean;
  ambient_rms?: number;
  min_rms_threshold?: number;
}

export interface MeetingStatus {
  active: boolean;
  elapsed_seconds: number;
  title: string;
}

export interface HealthCheck {
  id: string;
  label: string;
  ok: boolean;
  detail?: string;
  fix?: string;
}

export interface Health {
  ok: boolean;
  checks: HealthCheck[];
}

/** Curated accents per persona; the backend's colours are tuned for the old neon HUD. */
const PERSONA_ACCENT: Record<string, string> = {
  alfred: '#cfa85e',
  jarvis: '#72c6d9',
  friday: '#ec6a79',
};

export const PERSONAS = [
  { id: 'alfred', label: 'Alfred', honorific: 'sir' },
  { id: 'jarvis', label: 'Jarvis', honorific: 'sir' },
  { id: 'friday', label: 'Friday', honorific: 'boss' },
] as const;

/** "A.L.F.R.E.D." reads as shouting in running text; use the plain name. */
export function personaLabel(p: Persona): string {
  const known = PERSONAS.find((x) => x.id === p.name.toLowerCase());
  if (known) return known.label;
  const plain = p.display_name.replace(/\./g, '').trim();
  return plain ? plain.charAt(0).toUpperCase() + plain.slice(1).toLowerCase() : 'Alfred';
}

export function accentFor(name: string, fallback?: string): string {
  return PERSONA_ACCENT[name.toLowerCase()] ?? fallback ?? PERSONA_ACCENT.alfred;
}

function applyPersona(name: string, backendColor?: string) {
  const root = document.documentElement;
  const key = name.toLowerCase();
  root.dataset.persona = key;
  if (PERSONA_ACCENT[key]) root.style.removeProperty('--accent');
  else if (backendColor) root.style.setProperty('--accent', backendColor);
}

interface PersonaPayload {
  name: string;
  display_name: string;
  color?: string;
  accent_color?: string;
  secondary_color?: string;
}

function toPersona(p: PersonaPayload): Persona {
  const backend = p.color || p.accent_color;
  return {
    name: p.name,
    display_name: p.display_name,
    color: accentFor(p.name, backend),
    secondary_color: p.secondary_color,
  };
}

/** Everything the console knows about Alfred: the SSE stream plus a few polled endpoints. */
export function useAlfred() {
  const [orbState, setOrbState] = useState<OrbState>('idle');
  const [halted, setHalted] = useState(false);
  const [paused, setPaused] = useState(false);
  const [connected, setConnected] = useState(false);
  const [transcript, setTranscript] = useState<TranscriptLine[]>([]);
  const [nowPlaying, setNowPlaying] = useState<NowPlaying | null>(null);
  const [focus, setFocus] = useState<FocusState | null>(null);
  const [sentry, setSentry] = useState<SentryState | null>(null);
  const [acoustic, setAcoustic] = useState<AcousticStatus | null>(null);
  const [meeting, setMeeting] = useState<MeetingStatus>({ active: false, elapsed_seconds: 0, title: '' });
  const [approval, setApproval] = useState<PendingApproval | null>(null);
  const [alert, setAlert] = useState<NotchAlert | null>(null);
  const [caption, setCaption] = useState('');
  const [health, setHealth] = useState<Health | null>(null);
  // Bumped whenever what he knows about the user changes, and when he is asked to show it
  const [factsVersion, setFactsVersion] = useState(0);
  const [factsAsked, setFactsAsked] = useState(0);
  // index.html ships data-persona="alfred" so the first paint is already themed
  const [persona, setPersona] = useState<Persona>({ name: 'alfred', display_name: 'Alfred', color: PERSONA_ACCENT.alfred });
  const lineId = useRef(0);
  // Outlives a stream reconnect: the notch only reacts to an alert whose id it hasn't seen
  const alertId = useRef(0);
  // When the recording started, by this machine's clock. The meeting clock is derived from it,
  // because counting ticks falls behind whenever the tab is in the background.
  const meetingStartedAt = useRef(0);

  const adoptPersona = useCallback((p: PersonaPayload) => {
    setPersona(toPersona(p));
    applyPersona(p.name, p.color || p.accent_color);
  }, []);

  const adoptMeeting = useCallback((m: MeetingStatus) => {
    const elapsed = Math.max(0, Math.floor(m.elapsed_seconds || 0));
    meetingStartedAt.current = Date.now() - elapsed * 1000;
    setMeeting({ active: m.active === true, title: m.title || '', elapsed_seconds: elapsed });
  }, []);

  /** State the stream only reports when it changes: read it once, and again after every reconnect. */
  const sync = useCallback(() => {
    const get = (url: string) => fetch(url).then((r) => (r.ok ? r.json() : null));
    get('/api/persona/active')
      .then((d) => d?.name && adoptPersona(d))
      .catch(() => undefined);
    get('/api/approval')
      .then((d) => d && setApproval(d.pending ?? null))
      .catch(() => undefined);
    get('/api/meeting/status')
      .then((d) => d && typeof d.active === 'boolean' && adoptMeeting(d))
      .catch(() => undefined);
    get('/api/speech/status')
      .then((d) => {
        if (!d) return;
        if (typeof d.halted === 'boolean') setHalted(d.halted);
        if (typeof d.paused === 'boolean') setPaused(d.paused);
      })
      .catch(() => undefined);
    // Focus is only pushed while a session runs; without this, today's minutes and the
    // streak read as zero until the next session starts
    get('/api/focus/status')
      .then((d) => d && typeof d.active === 'boolean' && setFocus(d as FocusState))
      .catch(() => undefined);
  }, [adoptPersona, adoptMeeting]);

  useEffect(() => {
    sync();
  }, [sync]);

  // Event stream
  useEffect(() => {
    const es = new EventSource('/stream');
    let seenIncidents: number | null = null;
    let wasOpen = false;
    const raise = (kind: NotchAlert['kind'], text: string) => {
      alertId.current += 1;
      setAlert({ id: alertId.current, kind, text });
    };
    es.onopen = () => {
      setConnected(true);
      // A reconnect means events were missed (often a backend restart): everything shown may be stale
      if (wasOpen) sync();
      wasOpen = true;
    };
    es.onerror = () => {
      setConnected(false);
      setOrbState('idle'); // nothing is known to be listening or speaking any more
      setCaption('');
    };
    es.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        switch (data.type) {
          case 'state':
            setOrbState(data.value as OrbState);
            break;
          case 'omega':
            setFocus(data.value as FocusState);
            break;
          case 'halted':
            setHalted(data.value === true);
            break;
          case 'caption':
            // what is being said at this moment ('' once he stops)
            setCaption(typeof data.value === 'string' && data.value !== '[IGNORE]' ? data.value : '');
            break;
          case 'pause':
            setPaused(data.value === true);
            break;
          case 'sentry': {
            const s = data.value as SentryState;
            setSentry(s);
            const incidents = s.unseen_incidents ?? [];
            if (seenIncidents !== null && incidents.length > seenIncidents) {
              raise('sentry', String(incidents[incidents.length - 1] || 'Sentry spotted something.'));
            }
            seenIncidents = incidents.length;
            break;
          }
          case 'reminder':
          case 'sentry_alert': {
            const v = data.value;
            const text = typeof v === 'string' ? v : v?.text ?? v?.message ?? '';
            const kind = data.type === 'reminder' ? 'reminder' : 'sentry';
            raise(kind, String(text || (kind === 'reminder' ? 'A reminder.' : 'Sentry alert.')));
            break;
          }
          case 'transcript':
            lineId.current += 1;
            setTranscript((prev) =>
              [...prev, { id: lineId.current, author: data.author, text: data.value, at: Date.now() }].slice(-80),
            );
            break;
          case 'persona':
            adoptPersona(data.value as PersonaPayload);
            break;
          case 'meeting':
            adoptMeeting(data.value as MeetingStatus);
            break;
          case 'facts':
            setFactsVersion((n) => n + 1);
            if (data.value === 'show') setFactsAsked((n) => n + 1);
            break;
          case 'approval':
            setApproval((data.value as PendingApproval | null) ?? null);
            break;
        }
      } catch {
        return;
      }
    };
    return () => es.close();
  }, [adoptPersona, adoptMeeting, sync]);

  // Polled sources
  useEffect(() => {
    const poll = (fn: () => Promise<void>, ms: number) => {
      fn();
      return window.setInterval(fn, ms);
    };
    const ids = [
      poll(async () => {
        try {
          const d = await (await fetch('/api/spotify/now_playing')).json();
          setNowPlaying(d?.song && d.playing ? d : null);
        } catch {
          setNowPlaying(null);
        }
      }, 8000),
      poll(async () => {
        try {
          const r = await fetch('/api/acoustic/status');
          if (r.ok) setAcoustic(await r.json());
        } catch {
          return;
        }
      }, 4000),
      poll(async () => {
        try {
          const r = await fetch('/api/health');
          if (r.ok) setHealth(await r.json());
        } catch {
          setHealth(null);
        }
      }, 30000),
    ];
    return () => ids.forEach((id) => window.clearInterval(id));
  }, []);

  // Local tick for the meeting clock between server updates
  useEffect(() => {
    if (!meeting.active) return;
    const id = window.setInterval(
      () =>
        setMeeting((m) =>
          m.active ? { ...m, elapsed_seconds: Math.max(0, Math.floor((Date.now() - meetingStartedAt.current) / 1000)) } : m,
        ),
      1000,
    );
    return () => window.clearInterval(id);
  }, [meeting.active]);

  const switchPersona = useCallback(
    async (target: string) => {
      try {
        const r = await fetch('/api/persona/switch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ persona: target }),
        });
        const res = await r.json();
        if (res.active) adoptPersona(res.active);
      } catch (e) {
        console.error(e);
      }
    },
    [adoptPersona],
  );

  /** Pause or resume the sentence Alfred is speaking right now (the server decides if there is one). */
  const togglePause = useCallback(async () => {
    try {
      const r = await fetch('/api/speech/pause', { method: 'POST' });
      const d = r.ok ? await r.json() : null;
      if (d && typeof d.paused === 'boolean') setPaused(d.paused);
    } catch (e) {
      console.error(e);
    }
  }, []);

  const toggleHalt = useCallback(async () => {
    try {
      const r = await fetch(halted ? '/api/speech/resume' : '/api/speech/stop', { method: 'POST' });
      // Showing "Muted" while he is still listening would be worse than a button that did nothing
      if (r.ok) setHalted(!halted);
    } catch (e) {
      console.error(e);
    }
  }, [halted]);

  const toggleAcoustic = useCallback(async () => {
    try {
      const r = await fetch('/api/acoustic/toggle', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !acoustic?.active }),
      });
      if (r.ok) {
        const d = await r.json();
        setAcoustic((a) => ({ ...a, active: d.active }));
      }
    } catch (e) {
      console.error(e);
    }
  }, [acoustic]);

  const sendCommand = useCallback(async (command: string) => {
    const r = await fetch('/api/command', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ command }),
    });
    if (!r.ok) throw new Error(`command failed: ${r.status}`);
  }, []);

  const decideApproval = useCallback(async (decision: 'confirm' | 'cancel' | 'always') => {
    try {
      const r = await fetch('/api/approval', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision }),
      });
      // 409: already answered elsewhere (voice, Telegram) or expired. Any other failure means the
      // decision was NOT recorded, so the card has to stay up.
      if (r.ok || r.status === 409) setApproval(null);
    } catch (e) {
      console.error(e);
    }
  }, []);

  const dismissApproval = useCallback(() => setApproval(null), []);

  return {
    orbState,
    halted,
    // a sentence that finished or was cut off can't still be paused
    paused: paused && orbState === 'speaking',
    connected,
    transcript,
    nowPlaying,
    focus,
    sentry,
    acoustic,
    meeting,
    approval,
    alert,
    caption,
    health,
    factsVersion,
    factsAsked,
    persona,
    switchPersona,
    toggleHalt,
    togglePause,
    toggleAcoustic,
    sendCommand,
    decideApproval,
    dismissApproval,
  };
}

export type Alfred = ReturnType<typeof useAlfred>;
