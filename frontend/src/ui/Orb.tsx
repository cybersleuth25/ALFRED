import { useEffect, useRef, useState } from 'react';
import { useReducedMotion } from 'motion/react';
import type { OrbState } from '../lib/useAlfred';
import Core from './Core';

type Mode = OrbState | 'halted' | 'paused' | 'offline';

interface OrbProps {
  state: OrbState;
  halted: boolean;
  paused: boolean;
  connected: boolean;
  /** Persona accent, #rrggbb */
  color: string;
  /** Follow the pointer a little, for depth (the big one on the stage only) */
  interactive?: boolean;
  className?: string;
}

// What each mode asks of the shader. Values are eased toward, never jumped to.
interface Look {
  energy: number; // overall brightness and surface motion
  flow: number; // how fast the interior drifts
  swirl: number; // the orbiting highlight while thinking
  voice: number; // rings pushed outward by speech
  listen: number; // ripples drawn inward while listening
  dim: number; // 1 = drained of colour (muted, offline)
}

const LOOKS: Record<Mode, Look> = {
  offline: { energy: 0.12, flow: 0.15, swirl: 0, voice: 0, listen: 0, dim: 1 },
  halted: { energy: 0.1, flow: 0.08, swirl: 0, voice: 0, listen: 0, dim: 1 },
  paused: { energy: 0.22, flow: 0.12, swirl: 0, voice: 0, listen: 0, dim: 0.35 },
  idle: { energy: 0.38, flow: 0.3, swirl: 0, voice: 0, listen: 0, dim: 0 },
  listening: { energy: 0.62, flow: 0.55, swirl: 0, voice: 0, listen: 1, dim: 0 },
  processing: { energy: 0.7, flow: 1.25, swirl: 1, voice: 0, listen: 0, dim: 0 },
  speaking: { energy: 0.95, flow: 0.8, swirl: 0, voice: 1, listen: 0, dim: 0 },
};

const VERT = `attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}`;

// A sphere of slow light: fake-3D normals over a disc, domain-warped noise for the interior,
// a fresnel rim, two orbit lines, and state layers (swirl, voice rings, listening ripples).
const FRAG = `
precision highp float;
uniform vec2 u_res;uniform float u_time;uniform vec3 u_color;uniform vec2 u_mouse;
uniform float u_energy,u_flow,u_swirl,u_voice,u_listen,u_dim,u_phase;

vec3 hash3(vec3 p){p=vec3(dot(p,vec3(127.1,311.7,74.7)),dot(p,vec3(269.5,183.3,246.1)),dot(p,vec3(113.5,271.9,124.6)));return -1.+2.*fract(sin(p)*43758.5453123);}
float noise(vec3 p){vec3 i=floor(p),f=fract(p),u=f*f*(3.-2.*f);
  return mix(mix(mix(dot(hash3(i),f),dot(hash3(i+vec3(1,0,0)),f-vec3(1,0,0)),u.x),
                 mix(dot(hash3(i+vec3(0,1,0)),f-vec3(0,1,0)),dot(hash3(i+vec3(1,1,0)),f-vec3(1,1,0)),u.x),u.y),
             mix(mix(dot(hash3(i+vec3(0,0,1)),f-vec3(0,0,1)),dot(hash3(i+vec3(1,0,1)),f-vec3(1,0,1)),u.x),
                 mix(dot(hash3(i+vec3(0,1,1)),f-vec3(0,1,1)),dot(hash3(i+vec3(1,1,1)),f-vec3(1,1,1)),u.x),u.y),u.z);}
float fbm(vec3 p){float a=.5,s=0.;for(int i=0;i<4;i++){s+=a*noise(p);p=p*2.03+vec3(1.7,9.2,3.1);a*=.5;}return s;}
mat2 rot(float a){float c=cos(a),s=sin(a);return mat2(c,-s,s,c);}

// One tilted orbit line; the half that passes behind the sphere is hidden by it
float orbit(vec2 p,float tilt,float squash,float rad,float sphere,float w){
  vec2 q=rot(tilt)*p; float back=step(0.,q.y);
  float d=abs(length(vec2(q.x,q.y/squash))-rad);
  float line=smoothstep(w,0.,d);
  return line*mix(1.,1.-sphere,back);
}

void main(){
  vec2 p=(gl_FragCoord.xy-.5*u_res)/min(u_res.x,u_res.y)*2.;
  float t=u_phase;
  float R=.5;
  float d=length(p); float ang=atan(p.y,p.x);
  vec3 tint=mix(u_color,vec3(.56,.58,.6),u_dim);

  // The surface breathes; speech makes it tremble
  vec3 dir=vec3(p/max(d,1e-4),0.);
  float wob=fbm(dir*1.6+vec3(0.,0.,t*.35))*.07*u_energy
           +noise(dir*5.+vec3(0.,0.,u_time*2.6))*.035*u_voice;
  float r=R+wob;
  float inside=smoothstep(r+.006,r-.006,d);

  vec3 col=vec3(0.);
  // Interior
  float z=sqrt(max(r*r-d*d,0.));
  vec3 n=normalize(vec3(p+u_mouse*.05,z));
  vec3 q=n*2.1; q.xy=rot(t*.12+u_swirl*d*2.)*q.xy;
  float warp=fbm(q+vec3(0.,0.,t*.25));
  float f=fbm(q*1.5+warp*1.6+vec3(t*.18,0.,0.));
  float fil=pow(clamp(.5+f*1.35,0.,1.),3.4);
  float fres=pow(1.-z/max(r,1e-4),2.6);
  vec3 body=mix(tint,vec3(1.),fil*.4)*(.025+fil*(.85+u_energy*1.5));
  body+=mix(tint,vec3(1.),.35)*fres*(.55+u_energy*.75);
  body+=tint*exp(-d*d*7.)*(.1+u_energy*.34);
  // Thinking: a bright arc racing round the rim
  float sweep=pow(.5+.5*cos(ang-u_time*3.4),8.);
  body+=mix(tint,vec3(1.),.5)*fres*sweep*u_swirl*1.6;
  // Light from above-left, so it reads as a solid thing
  body*=.82+.3*dot(n,normalize(vec3(-.45,.6,.65)));
  col+=body*inside;

  // Glow around it
  float o=max(d-r,0.);
  float halo=exp(-o*7.)*.42+exp(-o*24.)*.5;
  col+=tint*halo*(.22+u_energy*.6)*(1.-inside);
  // Speaking: rings pushed outward
  float rings=pow(.5+.5*sin(o*46.-u_time*9.),6.)*exp(-o*5.5);
  col+=tint*rings*u_voice*.55*(1.-inside);
  // Listening: ripples drawn inward
  float rip=pow(.5+.5*sin(o*38.+u_time*5.),5.)*exp(-o*6.);
  col+=tint*rip*u_listen*.38*(1.-inside);

  // Two orbit lines
  float w=2.2/min(u_res.x,u_res.y)*2.;
  float o1=orbit(p,.42+t*.05,.3,R*1.42,inside,w);
  float o2=orbit(p,-.9-t*.035,.22,R*1.66,inside,w);
  col+=tint*(o1*.55+o2*.3)*(.5+u_energy*.6);
  // A bead travelling along the first orbit
  vec2 bq=rot(.42+t*.05)*p; float ba=u_time*(.5+u_flow*.9);
  vec2 bp=vec2(cos(ba),sin(ba)*.3)*R*1.42;
  float bead=exp(-dot(bq-bp,bq-bp)*2600.)*mix(1.,1.-inside,step(0.,bq.y));
  col+=mix(tint,vec3(1.),.6)*bead*1.2;

  col=1.-exp(-col*1.35);
  float a=clamp(max(col.r,max(col.g,col.b))*1.15,0.,1.);
  gl_FragColor=vec4(col,a);
}`;

function hexToRgb(hex: string): [number, number, number] {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  const n = m ? parseInt(m[1], 16) : 0x72c6d9;
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}

/**
 * The assistant as a sphere of light, drawn in a fragment shader so it stays at full frame
 * rate whatever React is doing. Falls back to the 2D ring when WebGL isn't available.
 */
export default function Orb({ state, halted, paused, connected, color, interactive = false, className = '' }: OrbProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const live = useRef({ state, halted, paused, connected, color });
  const redraw = useRef<(() => void) | null>(null);
  const reduce = useReducedMotion();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    live.current = { state, halted, paused, connected, color };
    redraw.current?.();
  }, [state, halted, paused, connected, color]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const gl = canvas.getContext('webgl', { premultipliedAlpha: true, alpha: true, antialias: false, powerPreference: 'high-performance' });
    if (!gl) {
      setFailed(true);
      return;
    }
    const compile = (type: number, src: string) => {
      const s = gl.createShader(type)!;
      gl.shaderSource(s, src);
      gl.compileShader(s);
      return gl.getShaderParameter(s, gl.COMPILE_STATUS) ? s : null;
    };
    const vs = compile(gl.VERTEX_SHADER, VERT);
    const fs = compile(gl.FRAGMENT_SHADER, FRAG);
    const prog = gl.createProgram()!;
    if (vs && fs) {
      gl.attachShader(prog, vs);
      gl.attachShader(prog, fs);
      gl.linkProgram(prog);
    }
    if (!vs || !fs || !gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      setFailed(true);
      return;
    }
    gl.useProgram(prog);
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, 'a');
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    const U = (name: string) => gl.getUniformLocation(prog, name);
    const u = {
      res: U('u_res'), time: U('u_time'), color: U('u_color'), mouse: U('u_mouse'), energy: U('u_energy'), flow: U('u_flow'),
      swirl: U('u_swirl'), voice: U('u_voice'), listen: U('u_listen'), dim: U('u_dim'), phase: U('u_phase'),
    };

    // Shading a 2x canvas buys nothing on something this soft
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    const cur: Look = { ...LOOKS.idle };
    const rgb = hexToRgb(live.current.color);
    const mouse = { x: 0, y: 0, tx: 0, ty: 0 };
    let raf = 0;
    let last = performance.now();
    let time = 0;
    let phase = 0;

    const draw = (now: number) => {
      const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
      last = now;
      const s = live.current;
      const mode: Mode = !s.connected ? 'offline' : s.halted ? 'halted' : s.paused ? 'paused' : s.state;
      const k = reduce ? 1 : 1 - Math.exp(-dt * 4.5);
      const target = LOOKS[mode];
      for (const key of Object.keys(cur) as (keyof Look)[]) cur[key] += (target[key] - cur[key]) * k;
      const want = hexToRgb(s.color);
      for (let i = 0; i < 3; i++) rgb[i] += (want[i] - rgb[i]) * k;
      mouse.x += (mouse.tx - mouse.x) * Math.min(1, dt * 3);
      mouse.y += (mouse.ty - mouse.y) * Math.min(1, dt * 3);
      if (!reduce) {
        time += dt;
        phase += dt * (0.35 + cur.flow); // interior drift speeds up and slows down without jumping
      }
      // Speech has phrasing: the voice layer rises and falls rather than humming
      const syllable = 0.55 + 0.45 * Math.abs(Math.sin(time * 5.1) * Math.sin(time * 2.3 + 0.7));

      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform2f(u.res, canvas.width, canvas.height);
      gl.uniform1f(u.time, time);
      gl.uniform1f(u.phase, phase);
      gl.uniform3f(u.color, rgb[0], rgb[1], rgb[2]);
      gl.uniform2f(u.mouse, mouse.x, mouse.y);
      gl.uniform1f(u.energy, cur.energy * (1 + cur.voice * (syllable - 0.75) * 0.5));
      gl.uniform1f(u.flow, cur.flow);
      gl.uniform1f(u.swirl, cur.swirl);
      gl.uniform1f(u.voice, cur.voice * syllable);
      gl.uniform1f(u.listen, cur.listen);
      gl.uniform1f(u.dim, cur.dim);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    };

    const frame = (now: number) => {
      draw(now);
      raf = requestAnimationFrame(frame);
    };
    const resize = () => {
      canvas.width = Math.max(1, Math.round(canvas.clientWidth * dpr));
      canvas.height = Math.max(1, Math.round(canvas.clientHeight * dpr));
      if (reduce) draw(performance.now());
    };
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();

    const onMove = (e: PointerEvent) => {
      const b = canvas.getBoundingClientRect();
      mouse.tx = Math.max(-1, Math.min(1, (e.clientX - (b.left + b.width / 2)) / (window.innerWidth / 2)));
      mouse.ty = Math.max(-1, Math.min(1, -(e.clientY - (b.top + b.height / 2)) / (window.innerHeight / 2)));
    };
    if (interactive && !reduce) window.addEventListener('pointermove', onMove, { passive: true });

    if (reduce) redraw.current = () => draw(performance.now());
    else raf = requestAnimationFrame(frame);

    const onVisibility = () => {
      if (reduce) return;
      cancelAnimationFrame(raf);
      if (!document.hidden) {
        last = performance.now();
        raf = requestAnimationFrame(frame);
      }
    };
    document.addEventListener('visibilitychange', onVisibility);

    return () => {
      cancelAnimationFrame(raf);
      observer.disconnect();
      window.removeEventListener('pointermove', onMove);
      document.removeEventListener('visibilitychange', onVisibility);
      redraw.current = null;
      gl.deleteProgram(prog);
      gl.deleteBuffer(buf);
    };
  }, [reduce, interactive]);

  if (failed) return <Core state={state} halted={halted} paused={paused} connected={connected} color={color} className={className} />;
  return <canvas ref={canvasRef} aria-hidden className={`block h-full w-full ${className}`} />;
}
