// Getting a Whisper model: the first-run card and the settings window.

import { api, button, field, guard, h, options, toast } from './util.js';

const LANGUAGES = [
  ['', 'Detect automatically'], ['en', 'English'], ['ar', 'Arabic'], ['zh', 'Chinese'], ['nl', 'Dutch'],
  ['fr', 'French'], ['de', 'German'], ['hi', 'Hindi'], ['it', 'Italian'], ['ja', 'Japanese'], ['ko', 'Korean'],
  ['pl', 'Polish'], ['pt', 'Portuguese'], ['ru', 'Russian'], ['es', 'Spanish'], ['tr', 'Turkish'],
  ['uk', 'Ukrainian'], ['ur', 'Urdu'], ['cy', 'Welsh'],
];

export const size = (bytes) => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.round(bytes / 1e6)} MB`);

export function downloadBar(download) {
  const part = download.total ? Math.min(download.done / download.total, 1) : 0;
  return h('div', {},
    h('span', {}, `Downloading, ${size(download.done)} of ${size(download.total)}`),
    h('div', { class: 'bar', role: 'progressbar', 'aria-valuenow': Math.round(part * 100), 'aria-valuemin': 0, 'aria-valuemax': 100 },
      h('i', { style: { width: `${part * 100}%` } })));
}

/** Call `draw` with the model list now, then every second while something is downloading. */
function watch(draw) {
  let timer;
  let stopped = false;
  async function check() {
    clearTimeout(timer);
    try {
      const list = await api('GET', '/models');
      if (stopped) return;
      draw(list);
      if (list.models.some((m) => m.download?.state === 'downloading')) timer = setTimeout(check, 1000);
    } catch {
      if (!stopped) timer = setTimeout(check, 3000);
    }
  }
  check();
  return { check, stop() { stopped = true; clearTimeout(timer); } };
}

/** The first-run card. It disappears once there is a model to transcribe with. */
export function setupCard() {
  const el = h('section', { class: 'getready', hidden: true });
  const watcher = watch(({ models, chosen, recommended }) => {
    const model = models.find((m) => m.name === chosen);
    el.hidden = model.installed;
    if (model.installed) return;
    const act = (path) => guard(async () => { await api('POST', path); await watcher.check(); });
    const { download } = model;
    if (download?.state === 'downloading') {
      el.replaceChildren(h('div', {}, h('h2', {}, `Getting ${model.title} ready`), downloadBar(download),
        h('p', { class: 'faded' }, 'You can record while this finishes.')),
      button('Cancel', act(`/models/${model.name}/cancel`)));
      return;
    }
    el.replaceChildren(
      h('div', {}, h('h2', {}, 'One download and you\u2019re ready to transcribe'),
        h('p', {}, `Whisper ${model.title} ${chosen === recommended ? 'is the best fit for this computer' : 'is the model you chose'}. It\u2019s ${size(model.size)} and works offline afterwards.`),
        download?.error && h('p', { class: 'problem' }, download.error)),
      button('Choose another', guard(() => openSettings(watcher.check))),
      button(download?.error ? 'Try again' : 'Download', act(`/models/${model.name}/use`), 'button main'));
  });
  return { el, check: watcher.check, stop: watcher.stop };
}

export async function openSettings(onclose) {
  const now = await api('GET', '/settings');
  const rows = h('ul', { class: 'models' });
  const watcher = watch(({ models, chosen, recommended }) => {
    const act = (method, path) => guard(async () => { await api(method, path); await watcher.check(); });
    const focused = document.activeElement?.dataset?.key;
    rows.replaceChildren(...models.map((m) => {
      const busy = m.download?.state === 'downloading';
      const inUse = m.name === chosen;
      return h('li', { class: inUse ? 'chosen' : '' },
        h('div', {},
          h('strong', {}, m.title), m.name === recommended && h('span', { class: 'best' }, 'Best for this computer'),
          h('p', { class: 'faded' }, `${m.about} (${m.installed ? 'downloaded' : size(m.size)})`),
          busy && downloadBar(m.download),
          m.download?.error && h('p', { class: 'problem' }, m.download.error)),
        h('div', { class: 'row' },
          m.removable && !inUse && button('Remove', act('DELETE', `/models/${m.name}`), 'link danger', { 'data-key': `x${m.name}`, 'aria-label': `Remove ${m.title}` }),
          busy ? button('Cancel', act('POST', `/models/${m.name}/cancel`), 'button', { 'data-key': m.name })
            : inUse && m.installed ? h('span', { class: 'inuse' }, 'In use')
              : button(m.installed ? 'Use' : 'Download', act('POST', `/models/${m.name}/use`), 'button main', { 'data-key': m.name, 'aria-label': `${m.installed ? 'Use' : 'Download'} ${m.title}` })));
    }));
    if (focused) rows.querySelector(`[data-key="${focused}"]`)?.focus();
  });

  const language = options(h('select'), LANGUAGES, now.language);
  const device = options(h('select'), [
    ['auto', 'Whatever is fastest'], ['cpu', 'Processor'], ['cuda', 'Nvidia graphics card'],
  ], now.device);
  const save = guard(async () => {
    await api('PUT', '/settings', { language: language.value, device: device.value });
    toast('Saved. This applies to the next transcript.');
  });
  language.addEventListener('change', save);
  device.addEventListener('change', save);

  const box = h('dialog', { class: 'wide', 'aria-label': 'Settings', onclose: () => { watcher.stop(); box.remove(); onclose?.(); } },
    h('h2', {}, 'Whisper model'),
    h('p', { class: 'faded' }, 'Bigger models hear better but take longer. Each one is downloaded once.'),
    rows,
    h('div', { class: 'pair' }, field('Language spoken', language), field('Run on', device)),
    h('div', { class: 'row' }, button('Close', () => box.close(), 'button main')));
  document.body.append(box);
  box.showModal();
}
