import { showLibrary } from './library.js';
import { showSession } from './session.js';
import { toast } from './util.js';

const app = document.getElementById('app');
let view = null; // { leave(): void, busy(): boolean }
let address = null;
let turn = 0;

async function route() {
  if (location.hash === address) return;
  if (view?.busy?.()) {
    history.replaceState(null, '', address || '#/');
    toast('Stop the recording before leaving this page.');
    return;
  }
  view?.leave?.();
  view = null;
  address = location.hash;
  turn += 1;
  const mine = turn;
  const match = address.match(/^#\/s\/(\d+)(?:\?t=([\d.]+))?$/);
  try {
    const next = match
      ? await showSession(app, Number(match[1]), match[2] ? Number(match[2]) : null)
      : await showLibrary(app);
    if (mine === turn) view = next;
    else next?.leave?.();
  } catch (error) {
    toast(error.message);
    if (match) location.hash = '#/';
  }
}

addEventListener('hashchange', route);
addEventListener('beforeunload', (event) => { if (view?.busy?.()) event.preventDefault(); });
route();
