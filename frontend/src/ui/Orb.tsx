import { useEffect, useRef, useState } from 'react';
import { useReducedMotion } from 'motion/react';
import type { OrbState } from '../lib/useAlfred';
import Core from './Core';
import { ORB_FILL } from './room';

type Mode = OrbState | 'halted' | 'paused' | 'offline';

interface OrbProps {
  state: OrbState;
  halted: boolean;
  paused: boolean;
  connected: boolean;
  /** Persona accent, #rrggbb */
  color: string;
  /** Parked in the corner: drawn at thumbnail resolution, and it stops following the pointer */
  small?: boolean;
  /** Each new value sends one ring of light outward (he woke up, someone else came on duty) */
  pulse?: string | number;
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

// A sphere of slow light. Noise is sampled at three depths inside a turning ball, so the near
// layer slides over the far ones and it reads as a volume; around it a glow, two orbit lines and
// a little dust, plus state layers (swirl, voice rings, listening ripples, one-off pulse).
// Everything expensive sits behind a distance test: most of the canvas is empty space.
const FRAG = `
precision highp float;
uniform vec2 u_res;uniform float u_time;uniform vec3 u_color;uniform vec2 u_mouse;
uniform float u_energy,u_flow,u_swirl,u_voice,u_listen,u_dim,u_phase,u_pulse;

float hash1(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}
vec3 hash3(vec3 p){p=vec3(dot(p,vec3(127.1,311.7,74.7)),dot(p,vec3(269.5,183.3,246.1)),dot(p,vec3(113.5,271.9,124.6)));return -1.+2.*fract(sin(p)*43758.5453123);}
float noise(vec3 p){vec3 i=floor(p),f=fract(p),u=f*f*(3.-2.*f);
  return mix(mix(mix(dot(hash3(i),f),dot(hash3(i+vec3(1,0,0)),f-vec3(1,0,0)),u.x),
                 mix(dot(hash3(i+vec3(0,1,0)),f-vec3(0,1,0)),dot(hash3(i+vec3(1,1,0)),f-vec3(1,1,0)),u.x),u.y),
             mix(mix(dot(hash3(i+vec3(0,0,1)),f-vec3(0,0,1)),dot(hash3(i+vec3(1,0,1)),f-vec3(1,0,1)),u.x),
                 mix(dot(hash3(i+vec3(0,1,1)),f-vec3(0,1,1)),dot(hash3(i+vec3(1,1,1)),f-vec3(1,1,1)),u.x),u.y),u.z);}
float fbm4(vec3 p){float a=.5,s=0.;for(int i=0;i<4;i++){s+=a*noise(p);p=p*2.05+vec3(1.7,9.2,3.1);a*=.52;}return s;}
float fbm(vec3 p){float a=.5,s=0.;for(int i=0;i<3;i++){s+=a*noise(p);p=p*2.05+vec3(1.7,9.2,3.1);a*=.5;}return s;}
mat2 rot(float a){float c=cos(a),s=sin(a);return mat2(c,-s,s,c);}

// One tilted orbit line; the half that passes behind the sphere is hidden by it
float orbit(vec2 p,float tilt,float squash,float rad,float sphere,float w){
  vec2 q=rot(tilt)*p; float back=step(0.,q.y);
  float d=abs(length(vec2(q.x,q.y/squash))-rad);
  // brighter toward the viewer, so the ring has a near side
  return smoothstep(w,0.,d)*mix(1.,(1.-sphere)*.45,back);
}

void main(){
  vec2 p=(gl_FragCoord.xy-.5*u_res)/min(u_res.x,u_res.y)*2.;
  float t=u_phase,R=${ORB_FILL.toFixed(3)};
  float d=length(p),ang=atan(p.y,p.x);
  vec3 tint=mix(u_color,vec3(.5,.53,.56),u_dim);
  vec3 deep=tint*tint*vec3(.8,.82,1.05);
  // What it brightens toward: cool white for a blue light, candle for a gold or a red one
  vec3 hot=mix(tint,mix(vec3(.9,.98,1.),vec3(1.,.84,.62),clamp((tint.r-tint.b)*1.7,0.,1.)),.64);

  // The surface breathes; speech makes it tremble
  float wob=0.;
  if(d>R*.7&&d<R*1.5){
    vec3 dir=vec3(p/max(d,1e-4),0.);
    wob=fbm(dir*1.5+vec3(0.,0.,t*.3))*.055*u_energy+noise(dir*4.5+vec3(0.,0.,u_time*2.4))*.03*u_voice;
  }
  float r=R+wob,px=2.4/min(u_res.x,u_res.y);
  float inside=smoothstep(r+px,r-px,d);
  vec3 col=vec3(0.);

  if(inside>0.){
    vec2 pn=p/r; float zn=sqrt(max(1.-dot(pn,pn),0.));
    vec3 body=vec3(0.);
    mat2 spin=rot(t*.16+u_mouse.x*.35),tip=rot(.38-u_mouse.y*.25);
    for(int k=0;k<3;k++){
      float fk=float(k);
      vec3 q=vec3(pn,zn*(1.-fk*.85));
      q.yz=tip*q.yz; q.xz=spin*q.xz; q.xy=rot(u_swirl*(1.-d/r)*2.4)*q.xy;
      q*=1.75+fk*.35;
      float w=noise(q*.9+vec3(t*.1,4.*fk,-t*.07));
      vec3 s=q+w*1.7+vec3(0.,t*.12,fk*7.);
      float f=k==0?fbm4(s):fbm(s);
      // Veins of light where the noise folds, over soft cloud
      float cloud=pow(clamp(.5+f*1.5,0.,1.),5.-fk*.7);
      float vein=pow(max(1.-abs(f)*3.4,0.),5.)*(.55-fk*.17);
      float fil=cloud+vein;
      vec3 c=mix(mix(tint,deep,.18+fk*.4),hot,clamp(cloud*cloud*.8+vein*.45,0.,1.)*(1.-fk*.3));
      body+=c*fil*(1.1-fk*.26)*(.55+u_energy*1.15);
    }
    float fres=pow(1.-zn,3.);
    body+=mix(tint,hot,.45)*fres*(.6+u_energy*.8);
    body+=deep*.1+mix(tint,hot,.3)*exp(-dot(pn,pn)*4.2)*(.06+u_energy*.42);
    // Thinking: a bright arc racing round the rim
    body+=hot*fres*pow(.5+.5*cos(ang-u_time*3.4),8.)*u_swirl*1.9;
    // Lit from above left, falling into shade at the lower right
    body*=.32+.98*max(dot(vec3(pn,zn),normalize(vec3(-.5,.62,.6))),0.);
    col+=body*inside;
  }

  float outside=1.-inside,o=max(d-r,0.);
  // Glow, a touch stronger on the lit side
  float lit=.8+.2*cos(ang-2.25);
  col+=tint*(exp(-o*6.5)*.34+exp(-o*26.)*.55)*(.2+u_energy*.62)*lit*outside;
  col+=tint*pow(.5+.5*sin(o*42.-u_time*9.),6.)*exp(-o*5.5)*u_voice*.5*outside;
  col+=tint*pow(.5+.5*sin(o*36.+u_time*5.),5.)*exp(-o*6.)*u_listen*.36*outside;

  // Two orbit lines, and a bead riding the first
  float w=2.*px;
  float t1=.42+t*.05,t2=-.9-t*.035;
  col+=tint*(orbit(p,t1,.3,R*1.42,inside,w)*.6+orbit(p,t2,.22,R*1.62,inside,w)*.34)*(.5+u_energy*.6);
  vec2 bq=rot(t1)*p; float ba=t*1.1;
  vec2 bp=vec2(cos(ba),sin(ba)*.3)*R*1.42;
  float bd=dot(bq-bp,bq-bp);
  col+=hot*(exp(-bd*3200.)*1.3+exp(-bd*260.)*.22)*mix(1.,outside,step(0.,bq.y));

  // Dust drifting round it
  vec2 g=vec2((ang+t*.09)*7.,(d-R)*15.),cell=floor(g);
  float h=hash1(cell+vec2(0.,17.));
  vec2 c=fract(g)-.5-(vec2(hash1(cell+3.1),hash1(cell+7.7))-.5)*.6;
  c.x*=d*2.1;
  float mote=smoothstep(.09,0.,length(c))*step(.8,h)*(.45+.55*sin(u_time*(.6+h)+h*40.));
  col+=tint*max(mote,0.)*outside*smoothstep(R,R+.1,d)*(.18+u_energy*.4);

  // One ring sent outward
  float ring=exp(-pow((d-R-u_pulse*.42)*26.,2.));
  col+=hot*ring*(1.-u_pulse)*(1.-u_pulse)*step(.001,u_pulse)*.9*outside;

  col=1.-exp(-col*1.4);
  col*=smoothstep(1.,.8,d);
  col+=(hash1(gl_FragCoord.xy+fract(u_time))-.5)/255.*step(.004,max(col.r,max(col.g,col.b)));
  col=max(col,0.);
  gl_FragColor=vec4(col,clamp(max(col.r,max(col.g,col.b))*1.15,0.,1.));
}`;

function hexToRgb(hex: string): [number, number, number] {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex.trim());
  const n = m ? parseInt(m[1], 16) : 0x72c6d9;
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}

const PULSE_MS = 1500;
const SMALL_PX = 150; // canvas size while parked
const SETTLE_MS = 700; // keep full resolution until the flight to the corner is over

/**
 * The assistant as a sphere of light, drawn in a fragment shader so it keeps moving whatever React
 * is doing. There is one for the life of the console: building a WebGL program stalls the page for
 * a third of a second, so it is moved around, never remounted. Falls back to the 2D ring when
 * WebGL isn't available.
 */
export default function Orb({ state, halted, paused, connected, color, small = false, pulse, className = '' }: OrbProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const live = useRef({ state, halted, paused, connected, color, small });
  const redraw = useRef<(() => void) | null>(null);
  const resize = useRef<(() => void) | null>(null);
  const pulseAt = useRef(-1);
  const reduce = useReducedMotion();
  const [failed, setFailed] = useState(false);
  const [generation, setGeneration] = useState(0); // bumped when the GPU gives the context back

  useEffect(() => {
    live.current = { state, halted, paused, connected, color, small };
    redraw.current?.();
  }, [state, halted, paused, connected, color, small]);

  useEffect(() => {
    if (pulse !== undefined) pulseAt.current = performance.now();
  }, [pulse]);

  useEffect(() => {
    const id = window.setTimeout(() => resize.current?.(), small ? SETTLE_MS : 0);
    return () => window.clearTimeout(id);
  }, [small]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const gl = canvas.getContext('webgl', { premultipliedAlpha: true, alpha: true, antialias: false, powerPreference: 'high-performance' });
    if (!gl) {
      setFailed(true);
      return;
    }
    // Compile and link without asking how it went: asking would block until the driver is done.
    // The frame loop checks back instead, and the orb fades in when it is ready.
    const parallel = gl.getExtension('KHR_parallel_shader_compile');
    const prog = gl.createProgram()!;
    for (const [type, src] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, FRAG]] as const) {
      const sh = gl.createShader(type)!;
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      gl.attachShader(prog, sh);
      gl.deleteShader(sh);
    }
    gl.linkProgram(prog);
    const buf = gl.createBuffer();
    const NAMES = ['res', 'time', 'color', 'mouse', 'energy', 'flow', 'swirl', 'voice', 'listen', 'dim', 'phase', 'pulse'] as const;
    let u: Record<(typeof NAMES)[number], WebGLUniformLocation | null> | null = null;

    const prepare = () => {
      if (parallel && !gl.getProgramParameter(prog, parallel.COMPLETION_STATUS_KHR)) return false;
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
        if (!gl.isContextLost()) setFailed(true);
        return false;
      }
      gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
      const loc = gl.getAttribLocation(prog, 'a');
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      u = Object.fromEntries(NAMES.map((n) => [n, gl.getUniformLocation(prog, `u_${n}`)])) as typeof u;
      canvas.style.opacity = '1';
      return true;
    };

    // Shading a 2x canvas buys nothing on something this soft. On a GPU that can't keep up it
    // steps down further rather than dropping frames.
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    let quality = 1;
    let slow = 0;
    const cur: Look = { ...LOOKS.offline };
    const rgb = hexToRgb(live.current.color);
    const mouse = { x: 0, y: 0, tx: 0, ty: 0 };
    let raf = 0;
    let last = performance.now();
    let lastTick = last;
    let time = 0;
    let phase = 0;

    const draw = (now: number) => {
      if (!u && !prepare()) return;
      if (!u) return;
      const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
      last = now;
      const s = live.current;
      const mode: Mode = !s.connected ? 'offline' : s.halted ? 'halted' : s.paused ? 'paused' : s.state;
      const k = reduce ? 1 : 1 - Math.exp(-dt * 4.5);
      const target = LOOKS[mode];
      for (const key of Object.keys(cur) as (keyof Look)[]) cur[key] += (target[key] - cur[key]) * k;
      const want = hexToRgb(s.color);
      for (let i = 0; i < 3; i++) rgb[i] += (want[i] - rgb[i]) * k;
      const m = 1 - Math.exp(-dt * 3);
      mouse.x += ((s.small ? 0 : mouse.tx) - mouse.x) * m;
      mouse.y += ((s.small ? 0 : mouse.ty) - mouse.y) * m;
      if (!reduce) {
        time += dt;
        phase += dt * (0.35 + cur.flow); // interior drift speeds up and slows down without jumping
      }
      // Speech has phrasing: the voice layer rises and falls rather than humming
      const syllable = 0.55 + 0.45 * Math.abs(Math.sin(time * 5.1) * Math.sin(time * 2.3 + 0.7));
      const since = pulseAt.current < 0 || reduce ? 1 : (performance.now() - pulseAt.current) / PULSE_MS;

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
      gl.uniform1f(u.pulse, since >= 1 ? 0 : 1 - Math.pow(1 - since, 2.4));
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    };

    const applySize = () => {
      // Full size again the moment it leaves the corner; small only once it has landed there
      const full = Math.round(canvas.clientWidth * dpr * quality);
      const px = Math.max(1, live.current.small ? Math.min(full, SMALL_PX) : full);
      if (canvas.width === px && canvas.height === px) return;
      canvas.width = px;
      canvas.height = px;
      draw(performance.now()); // resizing blanks the canvas; repaint before anyone sees it
    };
    resize.current = applySize;

    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      const gap = now - lastTick;
      lastTick = now;
      if (u && gap < 200) {
        slow = gap > 24 ? slow + 1 : Math.max(0, slow - 0.5);
        if (slow > 45 && quality > 0.5) {
          quality -= 0.25;
          slow = 0;
          applySize();
        }
      }
      // Light this slow looks the same at 72 as at 144; leave the other half of the frames to the page
      if (now - last < 11) return;
      draw(now);
    };

    const observer = new ResizeObserver(applySize);
    observer.observe(canvas);
    applySize();

    const onMove = (e: PointerEvent) => {
      mouse.tx = (e.clientX / window.innerWidth) * 2 - 1;
      mouse.ty = 1 - (e.clientY / window.innerHeight) * 2;
    };
    if (!reduce) window.addEventListener('pointermove', onMove, { passive: true });

    let poll = 0;
    if (reduce) {
      redraw.current = () => draw(performance.now());
      poll = window.setInterval(() => {
        draw(performance.now());
        if (u) window.clearInterval(poll);
      }, 60);
    } else {
      raf = requestAnimationFrame(frame);
    }

    const onVisibility = () => {
      if (reduce) return;
      cancelAnimationFrame(raf);
      if (!document.hidden) {
        last = lastTick = performance.now();
        raf = requestAnimationFrame(frame);
      }
    };
    document.addEventListener('visibilitychange', onVisibility);

    // Sleep, a driver update or a switch between graphics cards can take the context away
    const onLost = (e: Event) => {
      e.preventDefault();
      cancelAnimationFrame(raf);
      canvas.style.opacity = '0';
    };
    const onRestored = () => setGeneration((n) => n + 1);
    canvas.addEventListener('webglcontextlost', onLost);
    canvas.addEventListener('webglcontextrestored', onRestored);

    return () => {
      cancelAnimationFrame(raf);
      window.clearInterval(poll);
      observer.disconnect();
      window.removeEventListener('pointermove', onMove);
      document.removeEventListener('visibilitychange', onVisibility);
      canvas.removeEventListener('webglcontextlost', onLost);
      canvas.removeEventListener('webglcontextrestored', onRestored);
      redraw.current = null;
      resize.current = null;
      gl.deleteProgram(prog);
      gl.deleteBuffer(buf);
    };
  }, [reduce, generation]);

  if (failed) return <Core state={state} halted={halted} paused={paused} connected={connected} color={color} className={className} />;
  return <canvas ref={canvasRef} aria-hidden style={{ opacity: 0 }} className={`block h-full w-full transition-opacity duration-1000 ease-out ${className}`} />;
}
