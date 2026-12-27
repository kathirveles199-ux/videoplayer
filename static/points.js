const {heading, points: saved} = JSON.parse(document.getElementById('pointData').textContent);
const video = document.getElementById('editorVideo');
const rows = document.getElementById('pointRows');
const saveButton = document.getElementById('savePoints');
const status = document.getElementById('pointsStatus');
let points = saved;
let changed = false;

function formatTime(seconds) {
  if (seconds === null || seconds === undefined) return '';
  const tenths = Math.round(seconds * 10);
  const whole = Math.floor(tenths / 10);
  const pad = (n) => String(n).padStart(2, '0');
  const text = `${Math.floor(whole / 3600)}:${pad(Math.floor(whole / 60) % 60)}:${pad(whole % 60)}`;
  return tenths % 10 ? `${text}.${tenths % 10}` : text;
}

// Accepts 1:02:03, 2:03 or 123, each with optional decimals. Returns null for an empty box, NaN if unreadable.
function parseTime(text) {
  const value = text.trim();
  if (!value) return null;
  if (!/^(\d+:){0,2}\d+(\.\d+)?$/.test(value)) return NaN;
  return value.split(':').reduce((total, part) => total * 60 + Number(part), 0);
}

const now = () => Math.round(video.currentTime * 10) / 10;

function touch() {
  changed = true;
  saveButton.disabled = false;
  const untimed = points.filter((point) => point.start === null).length;
  status.textContent = `Not saved yet. ${points.length} points${untimed ? `, ${untimed} without a time` : ''}.`;
}

function cell(row, element) {
  row.insertCell().append(element);
  return element;
}

function button(label, name, onClick) {
  const element = document.createElement('button');
  element.type = 'button';
  element.textContent = label;
  element.setAttribute('aria-label', name);
  element.addEventListener('click', onClick);
  return element;
}

function timeInput(point, key, label) {
  const input = document.createElement('input');
  input.className = 'time-input';
  input.value = formatTime(point[key]);
  input.placeholder = '0:00:00';
  input.setAttribute('aria-label', label);
  input.addEventListener('change', () => {
    const value = parseTime(input.value);
    input.setAttribute('aria-invalid', Number.isNaN(value));
    if (Number.isNaN(value)) {
      status.textContent = 'Type times as hours:minutes:seconds, such as 1:02:30.';
      return;
    }
    point[key] = value;
    input.value = formatTime(value);
    touch();
  });
  return input;
}

function draw() {
  rows.replaceChildren(...points.map((point, index) => {
    const number = index + 1;
    const row = document.createElement('tr');

    const order = cell(row, document.createElement('input'));
    order.type = 'number';
    order.className = 'order-input';
    order.min = 1;
    order.value = number;
    order.setAttribute('aria-label', `Order number of point ${number}`);
    order.addEventListener('change', () => {
      const target = Math.min(Math.max(Number(order.value) || number, 1), points.length);
      points.splice(target - 1, 0, ...points.splice(index, 1));
      touch();
      draw();
    });

    const title = cell(row, document.createElement('input'));
    title.className = 'title-input';
    title.maxLength = 180;
    title.value = point.title;
    title.placeholder = `Point ${number}`;
    title.setAttribute('aria-label', `Title of point ${number}`);
    title.addEventListener('input', () => { point.title = title.value; touch(); });

    cell(row, timeInput(point, 'start', `Start of point ${number}`));
    cell(row, timeInput(point, 'end', `End of point ${number}`));

    const actions = row.insertCell();
    actions.append(
      button('Play', `Play point ${number}`, () => {
        if (point.start === null) return;
        video.currentTime = point.start;
        video.play().catch(() => {});
      }),
      button('Delete', `Delete point ${number}`, () => { points.splice(index, 1); touch(); draw(); }),
    );
    actions.lastChild.className = 'danger';
    return row;
  }));
}

// Give the next waiting point its start, and end the one before it at the same moment.
document.getElementById('markNext').addEventListener('click', () => {
  const time = now();
  let index = points.findIndex((point) => point.start === null);
  if (index === -1) {
    // No titles are waiting, so add a new point in time order.
    index = points.findIndex((point) => point.start > time);
    if (index === -1) index = points.length;
    points.splice(index, 0, {id: null, title: '', start: null, end: null});
  }
  const previous = points[index - 1];
  const next = points[index + 1];
  if (previous && previous.start !== null && previous.start >= time) {
    if (points[index].id === null && !points[index].title) points.splice(index, 1);
    status.textContent = `Point ${index} starts at ${formatTime(previous.start)}. Play past that before marking the next one.`;
    return;
  }
  if (previous && previous.start !== null && (previous.end === null || previous.end > time)) previous.end = time;
  points[index].start = time;
  points[index].end = next && next.start !== null ? next.start : null;
  touch();
  draw();
  rows.children[index].querySelector('.title-input').focus({preventScroll: true});
  rows.children[index].scrollIntoView({block: 'nearest'});
});

document.querySelectorAll('[data-skip]').forEach((element) => {
  element.addEventListener('click', () => { video.currentTime += Number(element.dataset.skip); });
});

document.getElementById('addPoint').addEventListener('click', () => {
  points.push({id: null, title: '', start: null, end: null});
  touch();
  draw();
  rows.lastChild.querySelector('.title-input').focus();
});

document.getElementById('pasteAdd').addEventListener('click', () => {
  const box = document.getElementById('pasteBox');
  const time = '((?:\\d+:){1,2}\\d+(?:\\.\\d+)?)';
  const pattern = new RegExp(`^(?:${time}(?:\\s*(?:-|–|—|to)\\s*${time})?[\\s,|-]*)?(.*)$`);
  for (const line of box.value.split('\n').map((text) => text.trim()).filter(Boolean)) {
    const [, start, end, title] = line.match(pattern);
    points.push({id: null, title, start: start ? parseTime(start) : null, end: end ? parseTime(end) : null});
  }
  box.value = '';
  touch();
  draw();
});

// A missing end means "until the next point", or the end of the video for the last one.
function fillEnds() {
  points.forEach((point, index) => {
    if (point.start === null || point.end !== null) return;
    const next = points.slice(index + 1).find((later) => later.start !== null);
    point.end = next ? next.start : Math.floor(video.duration * 100) / 100;
  });
}

saveButton.addEventListener('click', async () => {
  if (rows.querySelector('[aria-invalid=true]')) {
    status.textContent = 'Correct the highlighted time first.';
    return;
  }
  if (!Number.isFinite(video.duration)) {
    status.textContent = 'Wait for the video to load, then save again.';
    return;
  }
  fillEnds();
  saveButton.disabled = true;
  status.textContent = 'Saving…';
  try {
    const response = await fetch(`/admin/points/${heading}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({duration: video.duration, points}),
    });
    const reply = await response.json().catch(() => ({}));
    if (!response.ok) {
      draw();
      if (reply.row) rows.children[reply.row - 1].scrollIntoView({block: 'nearest'});
      throw new Error(reply.error || `The server answered ${response.status}.`);
    }
    points = reply.points;
    changed = false;
    draw();
    const untimed = points.filter((point) => point.start === null).length;
    status.textContent = `Saved ${points.length} points.${untimed ? ` ${untimed} have no time yet, so viewers do not see them.` : ''}`;
  } catch (error) {
    status.textContent = `Not saved. ${error.message}`;
    saveButton.disabled = false;
  }
});

window.addEventListener('beforeunload', (event) => { if (changed) event.preventDefault(); });
draw();
