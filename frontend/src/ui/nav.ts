import { Books, Code, Eye, House, Microphone, Timer, type Icon } from '@phosphor-icons/react';

export type View = 'home' | 'sentry' | 'focus' | 'notes' | 'research' | 'work';

export const NAV: { id: View; label: string; icon: Icon }[] = [
  { id: 'home', label: 'Home', icon: House },
  { id: 'sentry', label: 'Sentry', icon: Eye },
  { id: 'focus', label: 'Focus', icon: Timer },
  { id: 'notes', label: 'Notes', icon: Microphone },
  { id: 'research', label: 'Research', icon: Books },
  { id: 'work', label: 'Work', icon: Code },
];

