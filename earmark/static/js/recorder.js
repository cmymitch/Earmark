// Records the microphone, the sound of a shared tab or screen, or both, and saves
// it to the server every few seconds so a crash loses almost nothing.

import { api } from './util.js';

const PIECE_MS = 4000;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export class Recorder {
  constructor(sessionId, { onproblem, onended }) {
    this.sessionId = sessionId;
    this.onproblem = onproblem; // called with a message, or '' once saving works again
    this.onended = onended; // called when a sound source goes away
    this.levels = [];
    this.streams = [];
    this.pieces = [];
    this.sent = 0;
    this.active = 0; // milliseconds recorded before the current stretch
    this.since = null; // when the current stretch began, or null while paused
  }

  async start({ source, deviceId }) {
    try {
      const wantsScreen = source !== 'mic';
      if (wantsScreen) {
        if (!navigator.mediaDevices.getDisplayMedia) throw new Error('This browser can\u2019t record computer sound. Try Chrome or Edge.');
        const screen = await navigator.mediaDevices.getDisplayMedia({
          video: true, audio: { echoCancellation: false, noiseSuppression: false, suppressLocalAudioPlayback: false },
          systemAudio: 'include',
        });
        this.streams.push(screen);
        if (!screen.getAudioTracks().length) {
          throw new Error('No sound was shared. Start again and turn on the option to share audio.');
        }
      }
      if (source !== 'screen') {
        this.streams.push(await navigator.mediaDevices.getUserMedia({
          audio: {
            deviceId: deviceId ? { exact: deviceId } : undefined,
            // Call-style echo removal cuts out a lecturer at the far end of a room.
            echoCancellation: false, noiseSuppression: true, autoGainControl: true,
          },
        }));
      }

      this.context = new AudioContext();
      await this.context.resume();
      const mix = this.context.createMediaStreamDestination();
      this.analyser = this.context.createAnalyser();
      this.analyser.fftSize = 2048;
      for (const stream of this.streams) {
        const node = this.context.createMediaStreamSource(new MediaStream(stream.getAudioTracks()));
        node.connect(mix);
        node.connect(this.analyser);
        stream.getAudioTracks()[0].addEventListener('ended', () => this.media?.state !== 'inactive' && this.onended());
      }

      const type = ['audio/webm;codecs=opus', 'audio/mp4'].find((t) => MediaRecorder.isTypeSupported(t));
      this.media = new MediaRecorder(mix.stream, { mimeType: type, audioBitsPerSecond: 64000 });
      this.media.ondataavailable = (event) => {
        if (event.data.size) this.pieces.push(event.data);
        this.send();
      };
      this.stopped = new Promise((resolve) => { this.media.onstop = resolve; });

      await api('POST', `/sessions/${this.sessionId}/record`);
      this.media.start(PIECE_MS);
      this.since = performance.now();
      this.meter = setInterval(() => this.sample(), 100);
      this.keepAwake();
    } catch (error) {
      this.release();
      if (error.name === 'NotAllowedError') throw new Error('Recording was blocked. Allow access when the browser asks, then try again.');
      if (error.name === 'NotFoundError') throw new Error('No microphone was found. Plug one in, then try again.');
      if (error.name === 'NotReadableError') throw new Error('The microphone is in use by another app. Close it, then try again.');
      throw error;
    }
  }

  get paused() { return this.since === null; }

  get elapsed() {
    return (this.active + (this.since === null ? 0 : performance.now() - this.since)) / 1000;
  }

  pause() {
    if (this.paused || this.media.state !== 'recording') return;
    this.media.pause();
    this.active += performance.now() - this.since;
    this.since = null;
  }

  resume() {
    if (!this.paused || this.media.state !== 'paused') return;
    this.media.resume();
    this.since = performance.now();
  }

  /** Stop, wait until every piece is saved, then hand over for processing. */
  async stop() {
    if (this.since !== null) this.active += performance.now() - this.since;
    this.since = null;
    if (this.media.state !== 'inactive') this.media.stop();
    await this.stopped;
    this.release();
    await this.send();
    await api('POST', `/sessions/${this.sessionId}/finish`);
  }

  /** Send waiting pieces in order, retrying for as long as it takes. */
  send() {
    this.sending ??= (async () => {
      let failing = false;
      while (this.pieces.length) {
        try {
          await api('PUT', `/sessions/${this.sessionId}/chunks/${this.sent}`, this.pieces[0]);
          this.pieces.shift();
          this.sent += 1;
          if (failing) this.onproblem('');
          failing = false;
        } catch (error) {
          if (error.status === 404 || error.status === 409) {
            this.onproblem(`The recording can\u2019t be saved. ${error.message}`);
            throw error;
          }
          failing = true;
          this.onproblem('The recording isn\u2019t being saved because Earmark isn\u2019t responding. Keep this page open: it will catch up when Earmark is running again.');
          await wait(2000);
        }
      }
    })().finally(() => { this.sending = null; });
    this.sending.catch(() => {}); // stop() still sees the error; the timer doesn't need to
    return this.sending;
  }

  sample() {
    if (this.paused) return;
    const data = new Float32Array(this.analyser.fftSize);
    this.analyser.getFloatTimeDomainData(data);
    const level = data.reduce((top, v) => Math.max(top, Math.abs(v)), 0);
    // Timers slow down in background tabs, so place readings by time, not by count.
    const at = Math.floor(this.elapsed * 10);
    while (this.levels.length <= at) this.levels.push(level);
  }

  async keepAwake() {
    try { this.lock = await navigator.wakeLock?.request('screen'); } catch { /* optional */ }
  }

  release() {
    clearInterval(this.meter);
    for (const stream of this.streams) stream.getTracks().forEach((track) => track.stop());
    this.context?.close().catch(() => {});
    this.context = null;
    this.lock?.release().catch(() => {});
  }
}
