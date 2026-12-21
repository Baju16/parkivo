const $ = selector => document.querySelector(selector);
const dialog = $('dialog');
const icons = {
  parking: '<rect x="3" y="3" width="18" height="18" rx="4"/><path d="M10 17V7h3a3 3 0 0 1 0 6h-3"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18m-12 5 2 2 4-4"/>',
  car: '<path d="M4 10l2-5h12l2 5m-16 0h16l2 3v5H2v-5zm0 8v2m16-2v2M6 14h2m8 0h2"/>',
  wallet: '<rect x="2" y="6" width="20" height="14" rx="3"/><path d="M2 10h20M6 16h3"/>',
  refresh: '<path d="M20 6v5h-5m-11 7v-5h5m-5-4a8 8 0 0 1 15-1l1 3M4 13l1 3a8 8 0 0 0 15-1"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  pin: '<path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="2.7"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  plus: '<path d="M5 12h14M12 5v14"/>',
  search: '<circle cx="10.5" cy="10.5" r="7"/><path d="m16 16 5 5"/>',
  filter: '<path d="M3 7h3m4 0h11M3 17h11m4 0h3"/><circle cx="8" cy="7" r="2"/><circle cx="16" cy="17" r="2"/>',
  close: '<path d="m6 6 12 12M6 18 18 6"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  off: '<circle cx="12" cy="12" r="9"/><path d="m6 6 12 12"/>',
  enter: '<path d="M3 12h12m-5-5 5 5-5 5m5-14h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/>',
  more: '<path stroke-width="3.5" d="M5 12h.01M12 12h.01M19 12h.01"/>',
  bolt: '<path d="M14 2 4 14h7l-1 8 10-12h-7z"/>',
  accessible: '<circle cx="11" cy="4" r="2"/><path d="M10 8v6h6l3 6 2-1M10 10h5m-9 1a6 6 0 1 0 8 6"/>'
};
function icon(name) {
  return `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">${icons[name]}</svg>`;
}
document.querySelectorAll('[data-icon]').forEach(el => el.innerHTML = icon(el.dataset.icon));

const pages = {
  parking: ['Parking', 'parking', 'Miejsca parkingowe', 'Szukaj miejsca…'],
  rezerwacje: ['Rezerwacje', 'calendar', 'Rezerwacje', 'Miejsce lub użytkownik…'],
  postoje: ['Postoje', 'car', 'Postoje', 'Miejsce lub tablica…'],
  platnosci: ['Płatności', 'wallet', 'Płatności', 'Miejsce lub tablica…']
};
const statuses = {
  FREE: ['Wolne', 'check'],
  OCCUPIED: ['Zajęte', 'car'],
  RESERVED: ['Zarezerwowane', 'calendar'],
  OUT_OF_SERVICE: ['Wyłączone', 'off']
};
const types = {
  STANDARD: ['Standardowe', 'car'],
  EV: ['Ładowanie EV', 'bolt'],
  DISABLED: ['Dla osób z niepełnosprawnością', 'accessible']
};
const filters = {
  parking: Object.fromEntries(Object.entries(statuses).map(([key, [title]]) => [key, title])),
  rezerwacje: { ACTIVE: 'Aktywne' },
  postoje: { open: 'W trakcie', done: 'Zakończone' },
  platnosci: { due: 'Do zapłaty', paid: 'Opłacone' }
};
const esc = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;');
const options = choices => Object.entries(choices).map(([key, label]) =>
  `<option value="${key}">${esc(label)}</option>`).join('');
const date = value => new Date(value).toLocaleString('pl-PL', { dateStyle: 'short', timeStyle: 'short' });
const places = n => `${n} ${n === 1 ? 'miejsce' : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? 'miejsca' : 'miejsc'}`;
const place = item => [item.address, item.city].filter(Boolean).join(', ');
const lotDetails = item => [item.opening_hours, places(item.spaces_total)].filter(Boolean).join(' · ');
let lots = [], spaces = [], sessions = [], reservations = [];
let lotId = Number(localStorage.getItem('parkivo.lot'));
let page, loading = false, saving = false, toastTimer;
const lot = () => lots.find(item => item.id === lotId);
const spaceById = id => spaces.find(space => space.id === id);
const active = id => sessions.find(item => item.space_id === id && !item.ended_at);
// Sesje i statusy miejsc są niezależne. Aktywny postój wyklucza kolejną rezerwację.
const statusOf = space => active(space.id) ? 'OCCUPIED' : space.status;

async function api(path, method = 'GET', body) {
  const response = await fetch('/api/' + path, {
    method, signal: AbortSignal.timeout(10000), cache: 'no-store',
    headers: body && { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  });
  const result = await response.json().catch(() => null);
  if (!response.ok || !result) {
    let message = 'Nie udało się połączyć z usługą. Spróbuj ponownie.';
    if (response.status === 404) message = 'Nie znaleziono danych. Odśwież widok.';
    if (response.status === 422) message = 'Sprawdź poprawność wpisanych danych.';
    if (response.status === 409) {
      if (path === 'parking-lots') message = 'Parking o tej nazwie już istnieje.';
      else if (path.endsWith('/spaces')) message = 'Miejsce o tym numerze już istnieje.';
      else if (path.startsWith('billing/')) message = 'Sprawdź, czy postój zakończono i czy został już opłacony.';
      else message = 'Stan miejsca lub postoju się zmienił. Odśwież dane.';
    }
    throw new Error(message);
  }
  return result;
}

function notify(message) {
  clearTimeout(toastTimer);
  $('#toast').textContent = message;
  toastTimer = setTimeout(() => $('#toast').textContent = '', 4000);
}

function notice(message = '') {
  $('#notice').hidden = !message;
  $('#notice').textContent = message;
}

async function load(reset = false, warning = '') {
  if (loading) return;
  loading = true;
  $('#refresh').disabled = $('#add').disabled = $('#choose').disabled = true;
  $('#connection').textContent = 'Łączenie…';
  $('#connection').className = '';
  $('#panel').inert = $('#stats').inert = true;
  notice();
  try {
    lots = await api('parking-lots');
    if (!lot()) lotId = lots[0]?.id;
    const current = lot();
    $('#lot').textContent = current?.name ?? 'Brak parkingów';
    $('#address').textContent = current ? place(current) : 'Dodaj pierwszy parking';
    $('#meta-row').hidden = !current;
    $('#meta').textContent = current ? lotDetails(current) : '';
    $('#desc').hidden = !current?.description;
    $('#desc').textContent = current?.description ?? '';
    $('#add-label').textContent = current ? 'Dodaj miejsce' : 'Dodaj parking';
    if (current) localStorage.setItem('parkivo.lot', lotId);
    [spaces, sessions, reservations] = current ? await Promise.all([
      api(`parking-lots/${lotId}/spaces`), api('sessions'), api('reservations')
    ]) : [[], [], []];
    $('#connection').textContent = 'Online';
    $('#connection').className = 'online';
    $('#add').disabled = false;
    $('#panel').hidden = !current;
    $('#stats').hidden = !current;
    if (reset) setPage();
    else render();
    notice(warning);
  } catch {
    $('#connection').textContent = 'Offline';
    $('#connection').className = 'offline';
    if (!lot()) $('#address').textContent = 'Brak połączenia';
    $('#panel').hidden = $('#stats').hidden = true;
    notice(warning + ' Nie udało się pobrać danych parkingu. Użyj przycisku odświeżania u góry strony.');
  } finally {
    $('#refresh').disabled = $('#choose').disabled = false;
    $('#panel').inert = $('#stats').inert = false;
    loading = false;
  }
}

function setPage() {
  const hash = location.hash.slice(1);
  page = Object.hasOwn(pages, hash) ? hash : 'parking';
  $('nav').innerHTML = Object.entries(pages).map(([key, [label, symbol]]) =>
    `<a href="#${key}" ${key === page ? 'aria-current="page"' : ''}>${icon(symbol)}${label}</a>`).join('');
  $('#heading').textContent = pages[page][2];
  $('#query').placeholder = pages[page][3];
  $('#query').value = '';
  $('#filter').innerHTML = options({ '': 'Wszystkie statusy', ...filters[page] });
  $('#filter').parentElement.hidden = page === 'rezerwacje';
  render();
}

function button(action, id, label, symbol, cls = '') {
  return `<button type="button" class="${cls}" data-action="${action}" data-id="${id}">${symbol ? icon(symbol) : ''}${label}</button>`;
}

function card(space) {
  const status = statusOf(space);
  const session = active(space.id);
  const [type, symbol] = types[space.type];
  const actions = [];
  if (status === 'FREE') actions.push(button('reserve', space.id, 'Zarezerwuj', 'calendar'));
  if (session) actions.push(button('end', session.id, 'Zakończ postój', 'enter'));
  else if (status !== 'OUT_OF_SERVICE') actions.push(button('start', space.id, 'Wjazd', 'enter'));
  else actions.push(button('status', space.id, 'Przywróć miejsce', 'check'));
  return `<article class="card">
    <div class="card-top">
      <h3>${esc(space.number)}</h3>
      <span class="badge ${status}">${statuses[status][0]}</span>
      <button class="more" data-action="status" data-id="${space.id}" aria-label="Szczegóły miejsca ${space.id}">${icon('more')}</button>
    </div>
    <div class="sub">${icon(symbol)}${esc(type)}</div>
    <div class="card-actions">${session ? '<strong>' + esc(session.vehicle_plate) + '</strong>' : ''}${actions.join('')}</div>
  </article>`;
}

function record(item) {
  const space = spaceById(item.space_id);
  const booking = page === 'rezerwacje';
  const bill = page === 'platnosci';
  const info = booking ? `Rezerwacja #${item.id}` :
    date(item.started_at) + ' – ' + (item.ended_at ? date(item.ended_at) : 'teraz');
  let action = '';
  if (bill) action = button('quote', item.id, item.is_paid ? 'Pokaż wycenę' : 'Rozlicz', 'wallet');
  else if (!booking && !item.ended_at) action = button('end', item.id, 'Zakończ postój', 'enter');
  else if (booking && statusOf(space) === 'RESERVED' && item.id === reservations.findLast(r => r.space_id === space.id)?.id)
    action = button('start', space.id, 'Wjazd', 'enter');
  return `<article class="record">
    <strong>${esc(space.number)}</strong>
    <div><b>${esc(booking ? item.user_id : item.vehicle_plate)}</b><small>${info}</small></div>
    <span class="badge ${item.state}">${esc(filters[page][item.state] ?? item.state)}</span>
    ${action}</article>`;
}

function render() {
  const search = $('#query').value.trim().toLocaleLowerCase('pl');
  const filter = $('#filter').value;
  $('#stats').innerHTML = Object.entries(statuses).map(([key, [label, symbol]]) => `
    <button class="stat ${key}" data-action="filter" data-id="${key}" aria-pressed="${page === 'parking' && filter === key}">
      <span>${icon(symbol)}</span>
      <span>${label}<strong>${spaces.filter(space => statusOf(space) === key).length}</strong></span>
    </button>`).join('');
  const parking = page === 'parking';
  const booking = page === 'rezerwacje';
  const records = parking ? spaces : (booking ? reservations : sessions)
    .filter(row => spaceById(row.space_id) && (page !== 'platnosci' || row.ended_at))
    .map(row => ({ ...row, state: booking ? row.status : page === 'postoje' ?
      (row.ended_at ? 'done' : 'open') : (row.is_paid ? 'paid' : 'due') })).reverse();
  const matches = records.filter(row => {
    const number = parking ? row.number : spaceById(row.space_id).number;
    const text = [number, row.vehicle_plate, row.user_id].join(' ').toLocaleLowerCase('pl');
    return (!filter || filter === (parking ? statusOf(row) : row.state)) && text.includes(search);
  });
  $('#items').className = parking ? 'cards' : 'records';
  $('#items').innerHTML = matches.map(parking ? card : record).join('') ||
    `<div class="empty">${search || filter ? 'Brak wyników. ' + button('reset', '', 'Wyczyść filtry') :
      ({parking: 'Dodaj pierwsze miejsce na tym parkingu.', rezerwacje: 'Brak rezerwacji na tym parkingu.',
      postoje: 'Brak postojów na tym parkingu.', platnosci: 'Tutaj pojawią się zakończone postoje.'})[page]}</div>`;
}

function modal(title, content, submitLabel, save) {
  $('#dialog-heading').textContent = title;
  $('#fields').innerHTML = content;
  $('#error').textContent = '';
  $('#actions').innerHTML = submitLabel ? button('close', '', 'Anuluj') +
    `<button class="primary">${submitLabel}</button>` : '';
  $('form').onsubmit = async event => {
    event.preventDefault();
    if (!save || saving) return;
    const data = Object.fromEntries(new FormData(event.target));
    for (const key of Object.keys(data)) {
      data[key] = data[key].trim();
      if (data[key]) continue;
      // pola oznaczone data-optional można zostawić puste; nie wysyłamy ich do API
      if (event.target.querySelector(`[name="${key}"]`)?.hasAttribute('data-optional')) delete data[key];
      else {
        $('#error').textContent = 'Wypełnij wszystkie pola.';
        return;
      }
    }
    saving = true;
    $('#error').textContent = '';
    $('form').inert = true;
    try {
      const { message, warning, reset } = await save(data);
      dialog.close();
      notify(message);
      await load(reset, warning);
    } catch (error) {
      $('#error').textContent = error.name === 'Error' ? error.message :
        'Brak potwierdzenia. Odśwież dane przed ponowną próbą.';
    } finally {
      $('form').inert = false;
      saving = false;
    }
  };
  if (!dialog.open) dialog.showModal();
  dialog.querySelector('input, select, #fields button, .primary')?.focus();
}

function chooseLot() {
  modal('Wybierz parking', lots.map(item => button('choose', item.id,
    `<span>${esc(item.name)}<small>${esc(place(item))}<br>${esc(lotDetails(item))}</small></span>`, item.id === lotId ? 'check' : 'pin', 'choice')).join('') +
    button('lot', '', 'Dodaj parking', 'plus', 'primary'));
}

function addLot() {
  modal('Dodaj parking', `
    <label>Nazwa parkingu<input name="name" required maxlength="100" placeholder="np. Parking Centrum"></label>
    <label>Adres<input name="address" required maxlength="200" placeholder="Ulica i numer"></label>
    <label>Miasto (opcjonalnie)<input name="city" data-optional maxlength="100" placeholder="np. Kraków"></label>
    <label>Godziny otwarcia (opcjonalnie)<input name="opening_hours" data-optional maxlength="50" placeholder="np. całodobowo albo 06:00–22:00"></label>
    <label>Opis (opcjonalnie)<input name="description" data-optional maxlength="300" placeholder="np. wjazd od ul. Krótkiej"></label>`,
  'Dodaj parking', async data => {
    const created = await api('parking-lots', 'POST', data);
    lotId = created.id;
    return { message: 'Dodano parking.', reset: true };
  });
}

function addSpace() {
  if (!lot()) return addLot();
  modal('Dodaj miejsce', `
    <p>${esc(lot().name)}</p>
    <label>Numer miejsca<input name="number" maxlength="10" required placeholder="np. A-04"></label>
    <label>Typ miejsca<select name="type">${options(Object.fromEntries(
      Object.entries(types).map(([key, [title]]) => [key, title])))}</select></label>`,
  'Dodaj miejsce', async data => {
    await api(`parking-lots/${lotId}/spaces`, 'POST', data);
    location.hash = 'parking';
    return { message: 'Dodano miejsce.', reset: true };
  });
}

const patchStatus = (id, status) => api(`spaces/${id}/status`, 'PATCH', { status });

function changeStatus(space) {
  const title = 'Miejsce ' + space.number;
  const session = active(space.id);
  const description = `<p>${types[space.type][0]} · Status miejsca w rejestrze — ${statuses[space.status][0].toLowerCase()}</p>`;
  if (session) {
    modal(title, description + `<p>Trwa postój pojazdu <b>${esc(session.vehicle_plate)}</b> od ${date(session.started_at)}.</p>`
      + button('end', session.id, 'Zakończ postój', 'enter', 'primary'));
    return;
  }
  const transitions = {
    FREE: ['OCCUPIED', 'OUT_OF_SERVICE', 'RESERVED'],
    RESERVED: ['FREE', 'OCCUPIED', 'OUT_OF_SERVICE'],
    OCCUPIED: ['FREE', 'OUT_OF_SERVICE'],
    OUT_OF_SERVICE: ['FREE']
  };
  modal(title, description + `<label>Nowy status<select name="status" required>
    <option value="">Wybierz status</option>
    ${options(Object.fromEntries(transitions[space.status].map(key => [key, statuses[key][0]])))}
    </select></label><small>Ręczna zmiana dotyczy tylko miejsca. Nie zmienia rezerwacji ani postojów.</small>`,
  'Zmień status', async data => {
    await patchStatus(space.id, data.status);
    return { message: 'Zmieniono status miejsca.' };
  });
}

// W projekcie laboratoryjnym odbiór zdarzeń wymaga jawnego wywołania przez HTTP.
async function processEvents(service, id) {
  await api(service + '/consume-events', 'POST');
  const item = await api(service + '/' + id);
  if (service === 'spaces' ? item.status !== 'RESERVED' : !item.is_paid) throw new Error();
}

function reserve(space) {
  modal('Rezerwacja miejsca ' + space.number,
    '<label>Identyfikator użytkownika<input name="user_id" required maxlength="50" placeholder="np. jan.kowalski"></label>',
    'Zarezerwuj', async data => {
      await api('reservations', 'POST', { space_id: space.id, ...data });
      try {
        await processEvents('spaces', space.id);
        return { message: 'Zarezerwowano miejsce.' };
      } catch {
        return { message: 'Zapisano rezerwację.', warning: 'Nie potwierdzono blokady miejsca. Sprawdź status przed kolejną rezerwacją.' };
      }
    });
}

function start(space) {
  modal('Wjazd na miejsce ' + space.number,
    '<label>Numer rejestracyjny<input name="vehicle_plate" required placeholder="np. RZ 12345"></label>',
    'Rozpocznij postój', async data => {
      const current = await api('spaces/' + space.id);
      if (current.status !== space.status) throw new Error('Zmieniono status miejsca. Odśwież dane.');
      await api('sessions', 'POST', { space_id: space.id, vehicle_plate: data.vehicle_plate.toUpperCase() });
      let warning;
      if (current.status !== 'OCCUPIED') {
        try { await patchStatus(space.id, 'OCCUPIED'); }
        catch { warning = 'Postój trwa, ale nie udało się potwierdzić statusu miejsca w rejestrze.'; }
      }
      return { message: 'Rozpoczęto postój.', warning };
    });
}

function end(session) {
  const space = spaceById(session.space_id);
  modal('Zakończyć postój?', `<p>${esc(session.vehicle_plate)} · Miejsce ${esc(space.number)}</p>
    <p>Wjazd ${date(session.started_at)}. Po zakończeniu przejdź do płatności, aby rozliczyć postój.</p>`,
    'Zakończ postój', async () => {
      await api(`sessions/${session.id}/end`, 'POST');
      let warning;
      if (space.status === 'OCCUPIED') {
        try { await patchStatus(space.id, 'FREE'); }
        catch { warning = 'Zakończono postój. Sprawdź, czy miejsce zostało zwolnione w rejestrze.'; }
      }
      return { message: 'Zakończono postój.', warning };
    });
}

async function quote(session) {
  modal('Wycena postoju', '<p>Pobieranie wyceny…</p>');
  const request = new AbortController();
  dialog.addEventListener('close', () => request.abort(), { once: true });
  let price;
  try { price = await api('billing/quote/' + session.id); }
  catch {
    if (!request.signal.aborted) $('#fields').textContent = 'Nie udało się pobrać wyceny. Spróbuj ponownie.';
    return;
  }
  if (request.signal.aborted) return;
  const amount = new Intl.NumberFormat('pl-PL', { style: 'currency', currency: price.currency }).format(price.amount);
  modal('Wycena postoju', `<p>${esc(session.vehicle_plate)} · Miejsce ${esc(spaceById(session.space_id).number)}</p>
    <p>${date(session.started_at)} – ${date(session.ended_at)}</p>
    <p>Liczba rozpoczętych godzin — ${price.billable_hours}</p>
    <h3>${amount}</h3><small>${session.is_paid ? 'Postój opłacony' : 'Potwierdzenie zapisze płatność w Parkivo.'}</small>`,
  session.is_paid ? null : 'Potwierdź płatność', async () => {
    await api('billing/payments/' + session.id, 'POST');
    try {
      await processEvents('sessions', session.id);
      return { message: 'Zapisano płatność.' };
    } catch {
      return { message: 'Zapisano płatność.', warning: 'Nie potwierdzono aktualizacji postoju. Nie rejestruj płatności ponownie.' };
    }
  });
}

document.addEventListener('click', event => {
  const trigger = event.target.closest('[data-action]');
  if (!trigger || saving) return;
  const { action, id } = trigger.dataset;
  const space = spaceById(Number(id));
  const session = sessions.find(row => row.id === Number(id));
  switch (action) {
    case 'close': dialog.close(); break;
    case 'lot': addLot(); break;
    case 'choose':
      dialog.close();
      lotId = Number(id);
      load(true);
      break;
    case 'filter':
      if (page !== 'parking') {
        history.pushState(null, '', '#parking');
        setPage();
      }
      $('#filter').value = $('#filter').value === id ? '' : id;
      render();
      break;
    case 'reset': setPage(); break;
    case 'status': changeStatus(space); break;
    case 'reserve': reserve(space); break;
    case 'start': start(space); break;
    case 'end': end(session); break;
    case 'quote': quote(session); break;
  }
});
dialog.addEventListener('cancel', event => { if (saving) event.preventDefault(); });
$('#choose').onclick = chooseLot;
$('#add').onclick = addSpace;
$('#refresh').onclick = () => load();
$('#query').oninput = render;
$('#filter').onchange = render;
window.addEventListener('hashchange', setPage);
setPage();
load();
