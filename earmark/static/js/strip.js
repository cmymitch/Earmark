// The strip: the recording's waveform, with a folded corner for every note.

import { LABELS, clock, flag, h } from './util.js';

export class Strip {
  constructor(onseek) {
    this.onseek = onseek;
    this.peaks = [];
    this.duration = 0;
    this.time = 0;
    this.live = false;
    this.canvas = h('canvas');
    this.head = h('div', { class: 'head' });
    this.flags = h('div');
    this.el = h('div', {
      class: 'strip', role: 'slider', tabindex: '0', 'aria-label': 'Position in recording', 'aria-valuemin': '0',
    }, this.canvas, this.flags, this.head);
    const seek = (event) => {
      if (this.live || !this.duration) return;
      const box = this.el.getBoundingClientRect();
      const part = Math.min(Math.max((event.clientX - box.left) / box.width, 0), 1);
      this.onseek(part * this.duration);
    };
    this.el.addEventListener('pointerdown', (event) => {
      if (event.button || event.target.closest('.flag')) return;
      this.el.setPointerCapture(event.pointerId);
      seek(event);
    });
    this.el.addEventListener('pointermove', (event) => {
      if (this.el.hasPointerCapture(event.pointerId)) seek(event);
    });
    this.watcher = new ResizeObserver(() => this.draw());
    this.watcher.observe(this.el);
    this.theme = matchMedia('(prefers-color-scheme: dark)');
    this.redraw = () => this.draw();
    this.theme.addEventListener('change', this.redraw);
  }

  destroy() {
    this.watcher.disconnect();
    this.theme.removeEventListener('change', this.redraw);
  }

  update({ peaks = this.peaks, duration = this.duration, time = this.time, live = this.live }) {
    Object.assign(this, { peaks, duration, time, live });
    this.el.classList.toggle('live', live);
    this.head.style.left = `${duration ? Math.min(time / duration, 1) * 100 : 0}%`;
    this.el.setAttribute('aria-valuemax', Math.round(duration));
    this.el.setAttribute('aria-valuenow', Math.round(time));
    this.el.setAttribute('aria-valuetext', `${clock(time)} of ${clock(duration)}`);
    this.place();
    this.draw();
  }

  setNotes(notes) {
    this.flags.replaceChildren(...notes.filter((n) => n.t !== null).map((note) => {
      const name = `${LABELS[note.label]} at ${clock(note.t)}${note.text ? `: ${note.text.slice(0, 120)}` : ''}`;
      const el = h('button', {
        type: 'button', class: 'flag', title: name, 'aria-label': name, style: flag(note.label),
        onclick: () => !this.live && this.onseek(note.t),
      });
      el.t = note.t;
      return el;
    }));
    this.place();
  }

  place() {
    for (const el of this.flags.children) {
      el.style.left = `${this.duration ? Math.min(el.t / this.duration, 1) * 100 : 0}%`;
    }
  }

  draw() {
    const { width, height } = this.canvas.getBoundingClientRect();
    if (!width) return;
    const scale = devicePixelRatio || 1;
    if (this.canvas.width !== Math.round(width * scale) || this.canvas.height !== Math.round(height * scale)) {
      this.canvas.width = Math.round(width * scale);
      this.canvas.height = Math.round(height * scale);
    }
    const ctx = this.canvas.getContext('2d');
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const css = getComputedStyle(this.el);
    // Canvas can't read light-dark(), so borrow resolved colours from real elements.
    const ink = css.color;
    const bars = Math.floor(width / 4);
    const played = this.duration ? (this.time / this.duration) * bars : 0;
    // While recording, quiet rooms would look like silence without some gain.
    const gain = this.live ? 1 / Math.max(0.15, this.peaks.reduce((a, b) => Math.max(a, b), 0)) : 1;
    ctx.fillStyle = ink;
    for (let i = 0; i < bars; i += 1) {
      const from = Math.floor((i / bars) * this.peaks.length);
      const to = Math.max(from + 1, Math.floor(((i + 1) / bars) * this.peaks.length));
      let level = 0;
      for (let j = from; j < to; j += 1) level = Math.max(level, this.peaks[j] || 0);
      const tall = Math.max(2, Math.min(level * gain, 1) * height);
      ctx.globalAlpha = this.live || i < played ? 0.85 : 0.35;
      ctx.fillRect(i * 4, (height - tall) / 2, 2.5, tall);
    }
  }
}
