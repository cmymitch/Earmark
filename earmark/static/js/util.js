// Small helpers shared by every view.

export const LABELS = {
  note: 'Note', heading: 'Heading', important: 'Important', review: 'Review', task: 'Task',
};

/** Build an element. Children are added as text, so notes can never inject HTML. */
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (key === 'style') for (const [k, v] of Object.entries(value)) el.style.setProperty(k, v);
    else if (key === 'value' || key === 'checked' || key === 'disabled') el[key] = value;
    else el.setAttribute(key, value === true ? '' : value);
  }
  el.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

export function button(text, onclick, cls = 'button', props = {}) {
  return h('button', { type: 'button', class: cls, onclick, ...props }, text);
}

export function field(label, control, hint) {
  return h('label', { class: 'field' }, h('span', {}, label), control, hint && h('small', {}, hint));
}

export function options(select, choices, current) {
  select.append(...choices.map(([value, text]) => h('option', { value }, text)));
  select.value = current;
  return select;
}

export function clock(seconds) {
  const total = Math.max(0, Math.floor(seconds || 0));
  const pad = (n) => String(n).padStart(2, '0');
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor(total / 60) % 60;
  return hours ? `${hours}:${pad(minutes)}:${pad(total % 60)}` : `${minutes}:${pad(total % 60)}`;
}

export const flag = (label) => ({ '--flag': `var(--${label})` });

let toastTimer;
export function toast(message) {
  const el = document.getElementById('toast');
  el.textContent = message;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.textContent = ''; }, 6000);
}

/** Run an action and show the reason if it fails. */
export function guard(action) {
  return async (...args) => {
    try { return await action(...args); } catch (error) { toast(error.message); }
  };
}

export async function api(method, path, body) {
  const init = { method };
  if (body instanceof FormData || body instanceof Blob) init.body = body;
  else if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers = { 'Content-Type': 'application/json' };
  }
  let response;
  try {
    response = await fetch(`/api${path}`, init);
  } catch {
    throw new Error('Earmark isn\u2019t responding. Check that its window is still open.');
  }
  if (!response.ok) {
    let detail;
    try { detail = (await response.json()).detail; } catch { /* not JSON */ }
    const error = new Error(typeof detail === 'string' ? detail : `That didn\u2019t work (error ${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return response.status === 204 ? null : response.json();
}

/** Open a modal form. `submit` receives the form's values; an error keeps it open. */
export function dialog(title, action, fields, submit) {
  const problem = h('p', { class: 'problem', role: 'alert', hidden: true });
  const save = h('button', { class: 'button main' }, action);
  const form = h('form', {
    onsubmit: async (event) => {
      event.preventDefault();
      save.disabled = true;
      try {
        await submit(Object.fromEntries(new FormData(form)));
        box.close();
      } catch (error) {
        problem.textContent = error.message;
        problem.hidden = false;
      }
      save.disabled = false;
    },
  }, fields, problem, h('div', { class: 'row' }, button('Cancel', () => box.close()), save));
  const box = h('dialog', { 'aria-label': title, onclose: () => box.remove() }, h('h2', {}, title), form);
  document.body.append(box);
  box.showModal();
}
