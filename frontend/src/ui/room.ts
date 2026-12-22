import { useEffect, useState } from 'react';

/** Radius of the sphere as a share of half its canvas; the rest is room for glow and orbits */
export const ORB_FILL = 0.58;

export interface Room {
  w: number;
  h: number;
  /** Centre of the orb at home */
  cx: number;
  cy: number;
  /** Radius of the sphere, and the side of the square it is drawn in */
  r: number;
  box: number;
  /** Space kept for the line being spoken, above the command bar */
  captionTop: number;
}

const HEADER = 64;
const FOOT = 262; // command bar, suggestions, and three lines of speech
const STATUS = 34;

function measure(): Room {
  const w = window.innerWidth;
  const h = window.innerHeight;
  const captionTop = Math.max(HEADER + 150, h - FOOT);
  const space = captionTop - STATUS - HEADER;
  // The steeper orbit reaches 1.3 radii above and below the centre
  const r = Math.max(48, Math.min(space / 2.55, w * 0.2, 300));
  return { w, h, cx: w / 2, cy: HEADER + space / 2, r, box: (2 * r) / ORB_FILL, captionTop };
}

/** Where things stand in the room. The orb and the lines that reach for it share these numbers. */
export function useRoom(): Room {
  const [room, setRoom] = useState(measure);
  useEffect(() => {
    let raf = 0;
    const onResize = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => setRoom(measure()));
    };
    window.addEventListener('resize', onResize);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener('resize', onResize);
    };
  }, []);
  return room;
}
