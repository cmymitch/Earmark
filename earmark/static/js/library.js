import { LABELS, api, button, clock, dialog, field, flag, guard, h, options, toast } from './util.js';

const LANGUAGES = [
  ['', 'Detect automatically'], ['en', 'English'], ['ar', 'Arabic'], ['zh', 'Chinese'], ['nl', 'Dutch'],
  ['fr', 'French'], ['de', 'German'], ['hi', 'Hindi'], ['it', 'Italian'], ['ja', 'Japanese'], ['ko', 'Korean'],
  ['pl', 'Polish'], ['pt', 'Portuguese'], ['ru', 'Russian'], ['es', 'Spanish'], ['tr', 'Turkish'],
  ['uk', 'Ukrainian'], ['ur', 'Urdu'], ['cy', 'Welsh'],
];
const MODEL_NOTES = {
  tiny: 'Tiny: fastest, rough', base: 'Base: fast, fair', small: 'Small: good for most laptops',
  medium: 'Medium: slower, better', 'large-v3-turbo': 'Large v3 Turbo: very accurate, best with a graphics card',
  'large-v3': 'Large v3: most accurate, slowest',
};

export async function showLibrary(app) {
  document.title = 'Earmark';
  const [sessions, tasks] = await Promise.all([api('GET', '/sessions'), api('GET', '/tasks')]);
  const courses = [...new Set(sessions.map((s) => s.course).filter(Boolean))];

  const main = h('div');
  const search = h('input', { type: 'search', placeholder: 'Search notes and transcripts', 'aria-label': 'Search notes and transcripts' });
  let timer;
  let asked = 0;
  search.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(guard(async () => {
      const q = search.value.trim();
      asked += 1;
      const mine = asked;
      const found = q ? await api('GET', `/search?q=${encodeURIComponent(q)}`) : null;
      if (mine === asked) main.replaceChildren(found ? hits(found, q) : shelves(sessions, courses));
    }), 200);
  });

  main.append(shelves(sessions, courses));
  app.replaceChildren(h('div', { class: 'library' },
    h('header', {},
      h('h1', {}, h('img', { src: 'icon.svg', alt: '' }), 'Earmark'),
      h('div', { class: 'search' }, search),
      button('Settings', guard(openSettings)),
      button('New session', () => newSession(courses), 'button main')),
    h('div', { class: 'shelves' }, main, todo(tasks))));

  // Keep progress figures current while something is being worked on.
  const refresh = setInterval(async () => {
    if (search.value.trim() || !sessions.some(working)) return;
    try {
      sessions.splice(0, sessions.length, ...await api('GET', '/sessions'));
      if (!search.value.trim()) main.replaceChildren(shelves(sessions, courses));
    } catch { /* try again next time */ }
  }, 3000);
  return { leave: () => { clearInterval(refresh); clearTimeout(timer); } };
}

const working = (s) => s.status === 'processing' || ['queued', 'running'].includes(s.t_status);

function status(s) {
  if (s.status === 'empty') return 'Not recorded yet';
  if (s.status === 'recording') return 'Recording not finished';
  if (s.status === 'processing') return 'Preparing audio';
  if (s.status === 'error') return 'Recording failed';
  if (s.t_status === 'queued') return 'Waiting to transcribe';
  if (s.t_status === 'running') return `Transcribing ${Math.round(s.t_progress * 100)}%`;
  if (s.t_status === 'error') return 'Transcript failed';
  return clock(s.duration);
}

function shelves(sessions, courses) {
  if (!sessions.length) {
    return h('div', { class: 'empty' },
      h('h2', {}, 'Record your first lecture'),
      h('p', {}, 'Start a session, press record and jot notes as you listen. Each note is pinned to that moment, so you can jump back and hear it again. A transcript is written for you afterwards.'),
      button('New session', () => newSession(courses), 'button main'));
  }
  const groups = new Map();
  for (const s of sessions) groups.set(s.course, [...(groups.get(s.course) || []), s]);
  return h('div', {}, [...groups].map(([course, list]) => h('section', { class: 'course' },
    h('h2', {}, course || 'No course'),
    h('ul', { class: 'sheet' }, list.map((s) => h('li', {}, h('a', { class: 'entry', href: `#/s/${s.id}` },
      h('span', {}, h('strong', {}, s.title),
        h('span', { class: 'faded' }, new Date(s.created_at).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }))),
      h('span', { class: 'ribbon', 'aria-hidden': 'true' }, s.duration ? s.flags.map(([t, label]) =>
        h('i', { style: { ...flag(label), left: `${Math.min(t / s.duration, 1) * 96}%` } })) : []),
      h('span', { class: 'end' }, status(s)))))))));
}

function todo(tasks) {
  const list = h('ul');
  const none = h('p', { class: 'faded' }, 'Notes you label as a task show up here until you tick them off.');
  const check = () => { none.hidden = list.children.length > 0; };
  list.append(...tasks.map((task) => {
    const item = h('li', {},
      h('input', {
        type: 'checkbox', 'aria-label': `Done: ${task.text || 'Task'}`,
        onchange: async (event) => {
          try {
            await api('PATCH', `/notes/${task.id}`, { done: true });
            item.remove();
            check();
          } catch (error) { event.target.checked = false; toast(error.message); }
        },
      }),
      h('span', {}, task.text || 'Task', h('a', { href: link(task.session_id, task.t) }, task.title)));
    return item;
  }));
  check();
  return h('aside', { class: 'todo' }, h('h2', {}, 'Tasks'), none, list);
}

const link = (id, t) => `#/s/${id}${t === null ? '' : `?t=${t}`}`;

function hits(found, q) {
  if (!found.length) return h('p', {}, `Nothing matches \u201c${q}\u201d.`);
  const groups = new Map();
  for (const hit of found) groups.set(hit.session_id, [...(groups.get(hit.session_id) || []), hit]);
  return h('div', {}, [...groups.values()].map((list) => h('section', { class: 'course hits' },
    h('h2', {}, h('a', { href: link(list[0].session_id, null) }, list[0].title)),
    h('ul', { class: 'sheet' }, list.filter((x) => x.kind !== 'session').map((hit) =>
      h('li', {}, h('a', { href: link(hit.session_id, hit.t) },
        h('span', { class: 'faded' }, `${hit.kind === 'transcript' ? 'Transcript' : LABELS[hit.kind]}${hit.t === null ? '' : ` at ${clock(hit.t)}`}  `),
        hit.text)))))));
}

export function sessionFields(courses, s = {}) {
  return [
    field('Title', h('input', { name: 'title', required: true, maxlength: 200, value: s.title || '', autofocus: true })),
    field('Course', h('span', {},
      h('input', { name: 'course', maxlength: 100, value: s.course || '', list: 'courses' }),
      h('datalist', { id: 'courses' }, courses.map((value) => h('option', { value }))))),
    field('Key terms', h('textarea', { name: 'terms', maxlength: 1000, rows: 2, value: s.terms || '' }),
      'Names, acronyms and jargon that Whisper might mishear, such as OSPF or Burp Suite.'),
  ];
}

function newSession(courses) {
  dialog('New session', 'Create session', sessionFields(courses), async (values) => {
    const made = await api('POST', '/sessions', values);
    location.hash = `#/s/${made.id}`;
  });
}

async function openSettings() {
  const now = await api('GET', '/settings');
  dialog('Transcription settings', 'Save settings', [
    field('Whisper model', options(h('select', { name: 'model' }), now.models.map((m) => [m, MODEL_NOTES[m] || m]), now.model),
      'Each model is downloaded once, the first time it is used.'),
    field('Language spoken', options(h('select', { name: 'language' }), LANGUAGES, now.language)),
    field('Run on', options(h('select', { name: 'device' }), [
      ['auto', 'Graphics card if possible'], ['cpu', 'Processor'], ['cuda', 'Nvidia graphics card only'],
    ], now.device)),
  ], async (values) => {
    await api('PUT', '/settings', values);
    toast('Settings saved. They apply to the next transcript.');
  });
}
