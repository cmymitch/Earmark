import { sessionFields } from './library.js';
import { downloadBar } from './models.js';
import { Recorder } from './recorder.js';
import { Strip } from './strip.js';
import { LABELS, api, button, clock, dialog, flag, guard, h, field, options, toast } from './util.js';

// People reach for a note just after the thing they want to note was said.
const LEAD_IN = 3;

export async function showSession(app, id, startAt) {
  let s = await api('GET', `/sessions/${id}`);
  let recorder = null;
  let finishing = false;
  let slide = 0;
  let gone = false;
  let deckState = null;
  let pollTimer;
  let typedAt = null;

  const audio = h('audio', { preload: 'auto' });
  const strip = new Strip((t) => seek(t));
  const title = h('div');
  const deck = h('section', { class: 'deck', 'aria-label': 'Recording' });
  const desk = h('div', { class: 'desk' });
  const time = h('span', { class: 'time' });
  const notesEl = h('ol', { class: 'scroll' });
  const linesEl = h('div', { class: 'scroll' });
  const linesTools = h('div', { class: 'row' });
  const slideEl = h('div', { class: 'slide' });
  const slideName = h('span', { class: 'faded' });
  const warning = h('p', { class: 'problem', role: 'alert', hidden: true });

  const playable = () => s.status === 'ready';
  const now = () => {
    if (recorder) return recorder.elapsed;
    return playable() ? audio.currentTime : null;
  };
  const noteTime = () => {
    const t = now();
    return t !== null && recorder ? Math.max(0, t - LEAD_IN) : t;
  };

  function seek(t, play = false) {
    if (!playable()) return;
    audio.currentTime = Math.min(Math.max(t, 0), s.duration);
    if (play) audio.play().catch(() => {});
    tick();
  }

  // Header

  function renderTitle() {
    document.title = `${s.title} - Earmark`;
    title.replaceChildren(h('h1', {}, s.title), s.course ? h('span', { class: 'faded' }, s.course) : '');
  }

  const pdf = h('input', {
    type: 'file', accept: 'application/pdf,.pdf', hidden: true,
    onchange: guard(async () => {
      const file = pdf.files[0];
      pdf.value = '';
      if (!file) return;
      if (s.slides.length && !confirm('Replace the slides already in this session?')) return;
      const form = new FormData();
      form.append('file', file);
      toast('Adding slides\u2026');
      await api('POST', `/sessions/${id}/slides`, form);
      const fresh = await api('GET', `/sessions/${id}`);
      Object.assign(s, { slides: fresh.slides, marks: fresh.marks });
      slide = 0;
      renderDesk();
      if (recorder) await mark();
      toast('Slides added.');
    }),
  });

  const edit = guard(async () => {
    const all = await api('GET', '/sessions');
    const courses = [...new Set(all.map((x) => x.course).filter(Boolean))];
    dialog('Session details', 'Save details', sessionFields(courses, s), async (values) => {
      const saved = await api('PATCH', `/sessions/${id}`, values);
      Object.assign(s, { title: saved.title, course: saved.course, terms: saved.terms });
      renderTitle();
    });
  });

  const remove = guard(async () => {
    if (busy()) { toast('Stop the recording before deleting this session.'); return; }
    if (!confirm(`Delete \u201c${s.title}\u201d with its recording, notes and transcript? This can\u2019t be undone.`)) return;
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
    await api('DELETE', `/sessions/${id}`);
    location.hash = '#/';
  });

  // Recording and playback

  function renderDeck() {
    const next = recorder ? 'live' : finishing ? 'finishing' : s.status;
    if (next === deckState) return;
    deckState = next;
    if (next === 'live') deck.replaceChildren(strip.el, liveControls(), warning);
    else if (next === 'finishing' || next === 'processing') {
      deck.replaceChildren(h('p', {}, next === 'finishing' ? 'Saving the last of the recording\u2026' : 'Preparing the audio. You can carry on writing notes.'), warning);
    } else if (next === 'ready') {
      deck.replaceChildren(strip.el, playControls());
      audio.src = `/api/sessions/${id}/audio`;
      strip.update({ duration: s.duration, time: 0, live: false, peaks: [] });
      api('GET', `/sessions/${id}/peaks`).then((peaks) => strip.update({ peaks })).catch(() => {});
      if (startAt !== null) audio.addEventListener('loadedmetadata', () => { seek(startAt); startAt = null; }, { once: true });
    } else if (next === 'recording') {
      deck.replaceChildren(h('div', { class: 'controls' },
        h('p', {}, 'This recording was interrupted, or is still running in another tab. Everything saved so far can be kept.'),
        button('Finish recording', guard(async () => {
          await api('POST', `/sessions/${id}/finish`);
          await refresh();
        }), 'button main')));
    } else deck.replaceChildren(...setup());
  }

  function setup() {
    const source = (value, text, checked) => h('label', {}, h('input', { type: 'radio', name: 'source', value, checked }), text);
    const mics = options(h('select'), [['', 'Default microphone']], '');
    navigator.mediaDevices?.enumerateDevices().then((all) => {
      // Names are only visible once the browser has been given microphone access.
      const named = all.filter((d) => d.kind === 'audioinput' && d.label && d.deviceId !== 'default' && d.deviceId !== 'communications');
      options(mics, named.map((d) => [d.deviceId, d.label]), '');
    }).catch(() => {});
    const sources = h('fieldset', {}, h('legend', {}, 'What to record'),
      source('mic', 'Microphone, for a lecture in the room', true),
      source('screen', 'Computer sound, for an online lecture'),
      source('both', 'Both'));
    const file = h('input', {
      type: 'file', accept: 'audio/*,video/*,.m4a,.mkv,.opus', hidden: true,
      onchange: guard(async () => {
        if (!file.files[0]) return;
        const form = new FormData();
        form.append('file', file.files[0]);
        toast('Importing\u2026');
        await api('POST', `/sessions/${id}/import`, form);
        await refresh();
      }),
    });
    const go = button('Start recording', async () => {
      go.disabled = true;
      const made = new Recorder(id, {
        onproblem: (message) => { warning.textContent = message; warning.hidden = !message; },
        onended: () => {
          made.pause();
          renderPause();
          warning.textContent = 'A sound source was disconnected, so the recording is paused. Stop to keep what you have.';
          warning.hidden = false;
        },
      });
      try {
        await made.start({ source: sources.querySelector(':checked').value, deviceId: mics.value });
        recorder = made;
        s.status = 'recording';
        warning.hidden = true;
        renderDeck();
        renderLines();
        if (s.slides.length) await mark();
      } catch (error) { toast(error.message); }
      go.disabled = false;
    }, 'button main');
    return [
      s.status === 'error' ? h('p', { class: 'problem' }, s.error) : '',
      h('div', { class: 'setup' }, sources, field('Microphone', mics),
        h('div', { class: 'row' }, go, button('Import a recording', () => file.click()), file)),
    ];
  }

  const pauseButton = button('Pause', () => {
    if (recorder.paused) recorder.resume(); else recorder.pause();
    renderPause();
    tick();
  });
  function renderPause() { pauseButton.textContent = recorder?.paused ? 'Resume' : 'Pause'; }

  function liveControls() {
    strip.update({ live: true });
    renderPause();
    return h('div', { class: 'controls' }, time, pauseButton,
      button('Stop recording', async () => {
        const ending = recorder;
        finishing = true;
        try {
          const stopping = ending.stop();
          recorder = null;
          renderDeck();
          await stopping;
        } catch (error) { toast(error.message); }
        finishing = false;
        await refresh().catch((error) => toast(error.message));
      }, 'button stop'));
  }

  const playButton = button('Play', () => (audio.paused ? audio.play().catch(() => {}) : audio.pause()), 'button main');
  audio.addEventListener('play', () => { playButton.textContent = 'Pause'; });
  audio.addEventListener('pause', () => { playButton.textContent = 'Play'; });
  audio.addEventListener('timeupdate', () => tick());
  audio.addEventListener('error', () => { if (audio.getAttribute('src')) toast('This recording can\u2019t be played in this browser.'); });

  function playControls() {
    const speed = options(h('select', { 'aria-label': 'Playback speed' }),
      [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5].map((x) => [String(x), `${x}\u00d7 speed`]), '1');
    speed.addEventListener('change', () => { audio.defaultPlaybackRate = audio.playbackRate = Number(speed.value); });
    return h('div', { class: 'controls' }, playButton,
      button('Back 10 s', () => seek(audio.currentTime - 10)),
      button('Forward 10 s', () => seek(audio.currentTime + 10)),
      time, h('span', { class: 'grow' }), speed);
  }

  let nowLine = null;
  function tick() {
    if (recorder) {
      const t = recorder.elapsed;
      time.textContent = recorder.paused ? `${clock(t)} paused` : `${clock(t)} recording`;
      strip.update({ peaks: recorder.levels, duration: Math.max(t, 1), time: t });
      return;
    }
    if (!playable()) return;
    const t = audio.currentTime;
    time.textContent = `${clock(t)} of ${clock(s.duration)}`;
    strip.update({ time: t });

    const current = s.segments.findLast((g) => g.start <= t + 0.05);
    const line = current && t <= current.end + 1.5 ? linesEl.querySelector(`[data-id="${current.id}"]`) : null;
    if (line !== nowLine) {
      nowLine?.classList.remove('now');
      line?.classList.add('now');
      nowLine = line;
      if (line && !linesEl.querySelector('form') && !linesEl.matches(':hover')) {
        linesEl.scrollTo({ top: line.offsetTop - linesEl.clientHeight / 3 });
      }
    }
    // Follow the slides as they were shown, unless someone is browsing them while paused.
    const shown = s.marks.findLast((m) => m.t <= t + 0.05);
    if (shown && shown !== tick.shown) { slide = shown.idx; renderSlide(); }
    tick.shown = shown;
  }

  // Slides

  function renderSlide() {
    if (!s.slides.length) return;
    slide = Math.min(Math.max(slide, 0), s.slides.length - 1);
    slideEl.replaceChildren(h('img', {
      src: `/api/sessions/${id}/slides/${slide}?v=${s.slides[slide].file}`, alt: `Slide ${slide + 1}`,
    }));
    slideName.textContent = `${slide + 1} of ${s.slides.length}`;
  }

  const mark = guard(async () => {
    const t = now();
    if (t === null) return;
    const made = { t, idx: slide };
    await api('POST', `/sessions/${id}/marks`, made);
    s.marks = [...s.marks.filter((m) => m.t !== t), made].sort((a, b) => a.t - b.t);
  });

  function turnSlide(by) {
    const before = slide;
    slide += by;
    renderSlide();
    if (recorder && slide !== before) mark();
  }

  // Notes

  function add(label, text, t) {
    return api('POST', `/sessions/${id}/notes`, { label, text, t }).then((note) => {
      s.notes = [...s.notes, note].sort((a, b) => (a.t ?? -1) - (b.t ?? -1) || a.id - b.id);
      renderNotes();
      notesEl.querySelector(`[data-id="${note.id}"]`)?.scrollIntoView({ block: 'nearest' });
    });
  }

  function editor(value, label, save) {
    const area = h('textarea', { rows: 3, value, 'aria-label': 'Text' });
    const pick = label && options(h('select', { 'aria-label': 'Label' }), Object.entries(LABELS), label);
    const form = h('form', {
      onsubmit: guard(async (event) => { event.preventDefault(); await save(area.value.trim(), pick?.value); }),
      onkeydown: (event) => {
        if (event.key === 'Enter' && !event.shiftKey && event.target === area) { event.preventDefault(); form.requestSubmit(); }
        if (event.key === 'Escape') save(null);
      },
    }, area, h('div', { class: 'row' }, pick, h('button', { class: 'button main' }, 'Save'), button('Cancel', () => save(null))));
    setTimeout(() => area.focus());
    return form;
  }

  const stamp = (t) => (t === null ? h('span') : h('button', {
    type: 'button', class: 'stamp', disabled: !playable(), 'aria-label': `Play from ${clock(t)}`, onclick: () => seek(t, true),
  }, clock(t)));

  function noteItem(note) {
    const update = async (values) => {
      Object.assign(note, await api('PATCH', `/notes/${note.id}`, values));
      renderNotes();
    };
    const item = h('li', { class: `item ${note.label}${note.done ? ' done' : ''}`, 'data-id': note.id }, stamp(note.t),
      h('p', {},
        note.label === 'task' && h('input', {
          type: 'checkbox', checked: Boolean(note.done), 'aria-label': 'Done',
          onchange: guard((event) => update({ done: event.target.checked })),
        }),
        note.label === 'task' && ' ',
        !['note', 'heading'].includes(note.label) && h('span', { class: 'mark', style: flag(note.label) }, LABELS[note.label]),
        h('span', {}, note.text || (note.label === 'heading' ? 'Heading' : ''))),
      h('div', { class: 'tools' },
        button('Edit', () => item.replaceChildren(stamp(note.t), editor(note.text, note.label, async (text, label) => {
          if (text === null) renderNotes(); else await update({ text, label });
        })), 'link'),
        button('Delete', guard(async () => {
          await api('DELETE', `/notes/${note.id}`);
          s.notes = s.notes.filter((n) => n !== note);
          renderNotes();
        }), 'link danger')));
    return item;
  }

  function renderNotes() {
    strip.setNotes(s.notes);
    // Adding a note must not throw away one that is being edited.
    const open = new Map([...notesEl.querySelectorAll('form')].map((f) => [f.closest('li').dataset.id, f.closest('li')]));
    const active = document.activeElement?.closest?.('li form');
    if (active) open.delete(active.closest('li').dataset.id);
    notesEl.replaceChildren(...(s.notes.length ? s.notes.map((n) => open.get(String(n.id)) || noteItem(n))
      : [h('li', { class: 'faded' }, 'Notes you add are pinned to that moment in the recording.')]));
  }

  const box = h('textarea', {
    'aria-label': 'New note', placeholder: 'Write a note, then press Enter',
    oninput: () => { if (!box.value.trim()) typedAt = null; else typedAt ??= { t: noteTime() }; },
    onkeydown: (event) => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); submit('note'); }
    },
  });
  const submit = guard(async (label) => {
    const text = box.value.trim();
    if (!text && label === 'note') { box.focus(); return; }
    const t = typedAt ? typedAt.t : noteTime();
    box.value = '';
    typedAt = null;
    box.focus();
    try { await add(label, text, t); } catch (error) {
      if (!box.value) { box.value = text; typedAt = { t }; } // don't lose what they wrote
      throw error;
    }
  });
  const pens = Object.keys(LABELS).filter((l) => l !== 'note');

  // Transcript

  function lineItem(g) {
    const item = h('div', { class: 'item line', 'data-id': g.id }, stamp(g.start),
      button(g.text, () => seek(g.start, true), 'say'),
      h('div', { class: 'tools' },
        button('Add to notes', guard(() => add('note', g.text, g.start)), 'link'),
        s.t_status === 'done' && button('Edit', () => {
          const back = () => { const fresh = lineItem(g); item.replaceWith(fresh); if (nowLine === item) nowLine = null; };
          item.replaceChildren(stamp(g.start), editor(g.text, null, async (text) => {
            if (text) Object.assign(g, await api('PATCH', `/segments/${g.id}`, { text }));
            back();
          }));
        }, 'link')));
    return item;
  }

  function renderLines() {
    const running = ['queued', 'running'].includes(s.t_status);
    const again = guard(async () => {
      if (s.segments.length && !confirm('Write the transcript again? Any corrections you made to it will be lost.')) return;
      await api('POST', `/sessions/${id}/transcribe`);
      await refresh();
    });
    linesTools.replaceChildren(playable() && !running ? button('Transcribe again', again, 'link') : '');
    nowLine = null;
    let top = [];
    if (s.t_status === 'queued') top = [h('p', { class: 'faded' }, 'Waiting for another transcript to finish.')];
    else if (s.t_status === 'running' && s.download) {
      top = [h('p', {}, 'The transcript starts once the Whisper model is here.'), downloadBar(s.download)];
    } else if (s.t_status === 'running') {
      top = [h('p', {}, s.segments.length ? `Transcribing, ${Math.round(s.t_progress * 100)}% done` : 'Starting Whisper\u2026'),
        h('div', { class: 'bar' }, h('i', { style: { width: `${s.t_progress * 100}%` } }))];
    } else if (s.t_status === 'error') top = [h('p', { class: 'problem' }, `Transcribing failed: ${s.t_error}`)];
    else if (s.t_status === 'done' && !s.segments.length) top = [h('p', { class: 'faded' }, 'Whisper didn\u2019t hear any speech in this recording.')];
    else if (s.t_status === 'none') top = [h('p', { class: 'faded' }, 'The transcript is written after the recording ends.')];
    linesEl.replaceChildren(...top, ...s.segments.map(lineItem));
  }

  // Page

  function renderDesk() {
    desk.classList.toggle('with-slides', s.slides.length > 0);
    desk.replaceChildren(
      s.slides.length ? h('section', { class: 'pane', 'aria-label': 'Slides' },
        h('header', {}, h('h2', {}, 'Slides'), slideName,
          button('Previous', () => turnSlide(-1)), button('Next', () => turnSlide(1)),
          button('Pin here', guard(async () => {
            if (now() === null) { toast('Record or import audio first, then pin slides to it.'); return; }
            await mark();
            toast(`Slide ${slide + 1} will show from ${clock(now())}.`);
          }), 'button', { title: 'Show this slide from the current moment in the recording' })), slideEl) : '',
      h('section', { class: 'pane', 'aria-label': 'Notes' },
        h('header', {}, h('h2', {}, 'Notes')), notesEl,
        h('div', { class: 'composer' }, box,
          h('div', { class: 'row' }, button('Add note', () => submit('note'), 'button main'),
            pens.map((label, i) => button(LABELS[label], () => submit(label), 'pen', { style: flag(label), title: `Alt+${i + 1}` }))))),
      h('section', { class: 'pane', 'aria-label': 'Transcript' },
        h('header', {}, h('h2', {}, 'Transcript'), linesTools), linesEl));
    renderSlide();
  }

  async function refresh() {
    const fresh = await api('GET', `/sessions/${id}`);
    if (gone) return;
    const old = s;
    s = { ...fresh, notes: old.notes, marks: old.marks, slides: old.slides };
    renderDeck();
    if (old.status !== s.status) renderNotes(); // timestamps become clickable
    if (old.t_status !== s.t_status || old.t_progress !== s.t_progress || old.download?.done !== s.download?.done || old.status !== s.status) {
      const scroll = linesEl.scrollTop;
      renderLines();
      linesEl.scrollTop = scroll;
    }
    tick();
  }

  async function poll() {
    const waiting = s.status === 'processing' || (playable() && ['queued', 'running'].includes(s.t_status));
    if (waiting && !recorder && !finishing) await refresh().catch(() => {});
    if (!gone) pollTimer = setTimeout(poll, 1500);
  }

  function keys(event) {
    if (document.querySelector('dialog')) return;
    const pen = event.altKey && !event.ctrlKey && pens[Number(event.code.replace('Digit', '')) - 1];
    if (pen) { event.preventDefault(); submit(pen); return; }
    if (event.ctrlKey || event.metaKey || event.altKey || event.target.closest('input, textarea, select')) return;
    if (!playable()) return;
    if (event.code === 'Space' && !event.target.closest('button, a')) { event.preventDefault(); playButton.click(); }
    if (event.key === 'ArrowLeft') { event.preventDefault(); seek(audio.currentTime - 5); }
    if (event.key === 'ArrowRight') { event.preventDefault(); seek(audio.currentTime + 5); }
  }

  const busy = () => Boolean(recorder || finishing);

  renderTitle();
  app.replaceChildren(h('div', { class: 'session' },
    h('header', {}, h('a', { href: '#/' }, 'All sessions'), title, pdf,
      button('Add slides (PDF)', () => pdf.click()),
      button('Export notes', () => h('a', { href: `/api/sessions/${id}/export`, download: true }).click()),
      button('Details', edit),
      button('Delete', remove, 'link danger')),
    deck, desk));
  renderDeck();
  renderDesk();
  renderNotes();
  renderLines();
  tick();
  document.addEventListener('keydown', keys);
  const ticker = setInterval(() => recorder && tick(), 200);
  pollTimer = setTimeout(poll, 1500);

  return {
    busy,
    leave() {
      gone = true;
      clearInterval(ticker);
      clearTimeout(pollTimer);
      document.removeEventListener('keydown', keys);
      audio.pause();
      audio.removeAttribute('src');
      strip.destroy();
    },
  };
}
