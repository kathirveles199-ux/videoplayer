const video = document.getElementById('player');
const playButton = document.getElementById('playButton');
const message = document.getElementById('playerMessage');
const frame = document.getElementById('frame');
const watermark = document.getElementById('watermark');
const controls = document.getElementById('controls');
const toggle = document.getElementById('toggle');
const seek = document.getElementById('seek');
const time = document.getElementById('time');
const segments = document.getElementById('segments');
const nearby = document.getElementById('nearby');
const hint = document.getElementById('hint');
const mute = document.getElementById('mute');
const full = document.getElementById('full');
const heading = Number(video.dataset.heading);
const {points, state} = JSON.parse(document.getElementById('courseData').textContent);
let sessionId = null;
let locked = false; // every permitted viewing is complete

function show(text) {
  message.textContent = text;
  message.hidden = false;
}

function post(url, body) {
  return fetch(url, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
    keepalive: true, // lets the last report finish while the page closes
  });
}

// The stretches of video really played, so that skipping past a point does not tick it.
let played = [];
let playedFrom = null;
let playedTo = null;
let lastReport = 0;
let sending = false;

function closeStretch() {
  if (playedFrom !== null && playedTo > playedFrom) played.push([playedFrom, playedTo]);
  playedFrom = null;
}

function track() {
  if (video.seeking || sessionId === null) return;
  if (playedFrom === null) playedFrom = video.currentTime;
  playedTo = video.currentTime;
}

async function report() {
  if (sessionId === null || sending) return;
  const resumeFrom = playedFrom === null ? null : playedTo;
  closeStretch();
  playedFrom = resumeFrom;
  const batch = played;
  played = [];
  sending = true;
  lastReport = Date.now();
  try {
    const response = await post(`/watch/${heading}/progress`, {id: sessionId, position: video.currentTime, played: batch});
    if (response.ok) applyProgress(await response.json());
    else if (response.status === 401) location.reload(); // signed out
    else if (response.status !== 403) played = batch.concat(played);
  } catch {
    played = batch.concat(played); // send again with the next report
  } finally {
    sending = false;
  }
}

// A visit is recorded when someone presses play, not when the page opens.
playButton.addEventListener('click', async () => {
  playButton.disabled = true;
  message.hidden = true;
  try {
    const response = await post('/listen/start', {heading_id: heading});
    if (response.status === 401) {
      location.reload();
      return;
    }
    if (!response.ok) {
      show('You no longer have access to this video.');
      return;
    }
    sessionId = (await response.json()).id;
  } catch {
    playButton.disabled = false;
    show('Could not reach the server. Check your connection and try again.');
    return;
  }
  playButton.hidden = true;
  controls.hidden = false;
  wake();
  video.src = `/video/${heading}/${sessionId}`;
  video.addEventListener('loadedmetadata', () => {
    if (state.position < video.duration - 3) video.currentTime = state.position; // carry on where they stopped
  }, {once: true});
  video.play().catch(() => {}); // if autoplay is blocked, the controls are there to press
});

let currentPoint = -1;

// Points watched as often as allowed are skipped. Returns true if it moved or stopped the video.
// The point being played is left alone, so the last seconds of its final time are not cut off.
function skipUsedPoints() {
  const isUsed = (point) => state.closed.includes(point.id);
  let index = points.findIndex((point) => video.currentTime >= point.start && video.currentTime < point.end);
  if (index === -1 || index === currentPoint || !isUsed(points[index])) return false;
  closeStretch();
  while (index < points.length && isUsed(points[index])) index += 1;
  if (index < points.length) {
    video.currentTime = points[index].start;
    show('Skipped points that you have already watched as many times as allowed.');
  } else {
    // Nothing is left after here, so go back to the first point that can still be watched.
    const open = points.find((point) => !isUsed(point));
    video.pause();
    if (open) video.currentTime = open.start;
    show(open ? `You have reached the end. Point ${open.number} can still be watched.` : 'You have watched every point as many times as allowed.');
  }
  return true;
}

video.addEventListener('timeupdate', () => {
  if (video.seeking || skipUsedPoints()) return;
  track();
  const index = points.findIndex((point) => video.currentTime >= point.start && video.currentTime < point.end);
  if (index !== currentPoint) {
    currentPoint = index;
    drawCurrent();
    if (locked) finish();
    else report(); // tick the point just finished without waiting
  } else if (Date.now() - lastReport >= 10000) {
    report();
  }
});
video.addEventListener('seeking', () => {
  closeStretch();
  currentPoint = -1; // judge the new place afresh
});
video.addEventListener('pause', () => { track(); report(); });
video.addEventListener('ended', () => { if (locked) finish(); });
window.addEventListener('pagehide', report);

// Leaving the screen pauses the video: another tab, another window or app, or a locked phone.
function leave() {
  if (video.paused || sessionId === null) return;
  video.pause();
  show('Paused because you left this screen. Press play to continue.');
}
document.addEventListener('visibilitychange', () => { if (document.hidden) leave(); });
window.addEventListener('blur', leave);
video.addEventListener('play', () => { message.hidden = true; });

const topics = document.getElementById('topics');
const ticked = new Set(state.ticked);

function drawCompletion() {
  const {completions, limit} = state;
  document.getElementById('completionText').textContent = limit
    ? `Completed ${completions} of ${limit} times`
    : `Completed ${completions} ${completions === 1 ? 'time' : 'times'}`;
  const marks = document.getElementById('completionMarks');
  marks.replaceChildren(...Array.from({length: Math.min(limit || 0, 10)}, (_, i) => {
    const mark = document.createElement('i');
    mark.className = i < completions ? 'mark done' : 'mark';
    mark.textContent = i < completions ? '✓' : i + 1;
    return mark;
  }));
  document.getElementById('viewingText').textContent = `${ticked.size} of ${points.length} points watched this time`;
  const bar = document.getElementById('viewingBar');
  bar.max = points.length || 1;
  bar.value = ticked.size;
  drawTimeline();
  points.forEach((point, i) => {
    const done = ticked.has(point.id);
    const used = state.closed.includes(point.id);
    topics.children[i].classList.toggle('done', done);
    topics.children[i].classList.toggle('used', used);
    topics.children[i].querySelector('.count').textContent = state.point_limit ? `Watched ${Math.min(state.times[point.id], state.point_limit)} of ${state.point_limit}` : '';
    topics.children[i].querySelector('.tick').textContent = done ? '✓' : '';
    topics.children[i].querySelector('.tick').setAttribute('aria-label', done ? 'Watched' : '');
  });
}

function drawCurrent() {
  [...topics.children].forEach((row, i) => row.classList.toggle('current', i === currentPoint));
  drawTimeline();
  const row = topics.children[currentPoint];
  // Move only the list, never the page.
  if (row) topics.scrollTop = row.offsetTop - topics.offsetTop - topics.clientHeight / 3;
}

topics.append(...points.map((point) => {
  const row = document.createElement('li');
  const jump = document.createElement('button');
  jump.type = 'button';
  for (const [name, text] of [['number', point.number], ['title', point.title], ['count', ''], ['at', clock(point.start)], ['tick', '']]) {
    const part = document.createElement('span');
    part.className = name;
    part.textContent = text;
    if (name === 'tick') part.setAttribute('role', 'img');
    jump.append(part);
  }
  jump.addEventListener('click', () => jumpTo(point));
  row.append(jump);
  return row;
}));

function jumpTo(point) {
  if (locked) return;
  if (state.closed.includes(point.id)) {
    show(`You have already watched point ${point.number} as many times as allowed.`);
    return;
  }
  state.position = point.start;
  if (sessionId === null) playButton.click();
  else {
    video.currentTime = point.start;
    video.play().catch(() => {});
  }
}

function applyProgress(reply) {
  state.completions = reply.completions;
  state.limit = reply.limit;
  state.times = reply.times;
  state.closed = reply.closed;
  ticked.clear();
  reply.ticked.forEach((id) => ticked.add(id));
  drawCompletion();
  if (!reply.finished) return;
  locked = reply.limit !== null && reply.completions >= reply.limit;
  if (!locked) show(`Well done. You have completed this video ${reply.completions === 1 ? 'once' : `${reply.completions} times`}. The ticks start again for the next time.`);
  else if (video.ended || video.paused) finish();
}

function finish() {
  sessionId = null;
  video.pause();
  if (isFull()) toggleFull();
  controls.hidden = true;
  show(`You have completed this video ${state.completions} ${state.completions === 1 ? 'time' : 'times'}, which is all you were given.`);
}

// The timeline is divided into points: green once watched this time, blue for the one playing.
const EDGE = 8; // half the width of the slider's handle, which never passes the ends of the bar
const pointAt = (seconds) => points.find((point) => seconds >= point.start && seconds < point.end);
const videoLength = () => video.duration || (points.length ? points[points.length - 1].end : 1);

function drawTimeline() {
  const width = segments.clientWidth;
  if (!width) return; // the controls are not showing yet
  const ratio = window.devicePixelRatio || 1;
  segments.width = width * ratio;
  segments.height = segments.clientHeight * ratio;
  const canvas = segments.getContext('2d');
  const scale = segments.width / videoLength();
  const typical = (points.length ? segments.width / points.length : 0) / ratio;
  const gap = typical >= 5 ? 2 * ratio : 0;

  function paint(start, end, colour, smallest) {
    canvas.fillStyle = colour;
    canvas.fillRect(start * scale, 0, Math.max((end - start) * scale - gap, smallest * ratio), segments.height);
  }
  canvas.fillStyle = '#ffffff40';
  canvas.fillRect(0, 0, segments.width, segments.height);
  // With hundreds of points each is about a pixel wide, so neighbours in the same state are joined
  // into one stretch. Painting the shortest stretches last, at least 2 pixels wide, keeps a single
  // missed point visible among many watched ones.
  const stretches = [];
  for (const point of points) {
    const done = ticked.has(point.id);
    const last = stretches[stretches.length - 1];
    if (!gap && last && last.done === done && point.start - last.end < 1) last.end = point.end;
    else stretches.push({start: point.start, end: point.end, done});
  }
  stretches.sort((a, b) => (b.end - b.start) - (a.end - a.start));
  for (const {start, end, done} of stretches) paint(start, end, done ? '#2fbf71' : '#e4e9ef', 2);
  const playing = points[currentPoint];
  if (playing) paint(playing.start, playing.end, '#4da3ff', 4);
  drawNearby(typical);
}

// When the segments are too narrow to read, show the points around this moment at full size.
function drawNearby(typical) {
  nearby.hidden = typical >= 26 || points.length < 2;
  if (nearby.hidden) return;
  const count = Math.min(points.length, Math.max(3, Math.floor(nearby.clientWidth / 62)), 11);
  let centre = currentPoint;
  if (centre < 0) centre = Math.max(0, points.findIndex((point) => point.end > video.currentTime));
  const first = Math.min(Math.max(centre - Math.floor(count / 2), 0), points.length - count);
  nearby.replaceChildren(...points.slice(first, first + count).map((point, i) => {
    const button = document.createElement('button');
    const done = ticked.has(point.id);
    button.type = 'button';
    button.textContent = done ? `${point.number} ✓` : point.number;
    button.title = point.title;
    button.className = `${done ? 'done' : ''} ${first + i === currentPoint ? 'current' : ''}`;
    button.setAttribute('aria-label', `Point ${point.number}, ${point.title}${done ? ', watched' : ''}`);
    button.addEventListener('click', () => jumpTo(point));
    return button;
  }));
}

function showHint(seconds) {
  const point = pointAt(seconds);
  hint.textContent = point
    ? `${ticked.has(point.id) ? '✓ ' : ''}${point.number} · ${point.title} · ${clock(seconds)}`
    : clock(seconds);
  hint.hidden = false;
  const bar = segments.clientWidth;
  const x = EDGE + (seconds / videoLength()) * bar;
  const half = hint.offsetWidth / 2;
  hint.style.left = `${Math.min(Math.max(x, half), Math.max(half, bar + 2 * EDGE - half))}px`;
}
seek.addEventListener('pointermove', (event) => {
  const box = segments.getBoundingClientRect();
  const share = Math.min(Math.max((event.clientX - box.left) / box.width, 0), 1);
  showHint(share * videoLength());
});
seek.addEventListener('pointerleave', () => { hint.hidden = true; });
seek.addEventListener('blur', () => { hint.hidden = true; });
const timelineSize = new ResizeObserver(drawTimeline);
timelineSize.observe(segments);
drawCompletion();

video.addEventListener('error', async () => {
  if (locked) return;
  if (isFull()) toggleFull(); // the message sits below the player
  // The player cannot see why a request failed, so ask the page itself.
  const page = await fetch(location.href).catch(() => null);
  if (page && page.redirected) {
    location.reload(); // signed out
    return;
  }
  const unsupported = video.error && video.error.code === MediaError.MEDIA_ERR_SRC_NOT_SUPPORTED;
  if (page && page.status === 403) {
    show('Playback stopped. Your access to this video may have ended; reload the page to check.');
  } else if (page && page.ok && unsupported) {
    show('This device cannot play this video format. Ask the owner to upload it as an MP4 (H.264).');
  } else {
    show('Playback was interrupted. Reload the page to try again.');
  }
});

// The browser's own controls are not used because their full-screen button enlarges the video
// alone and leaves the watermark behind. Full screen here enlarges the frame that holds both.
function moveWatermark() {
  const x = Math.random() * 100;
  const y = Math.random() * 80; // stay above the controls
  watermark.style.left = `${x}%`;
  watermark.style.top = `${y}%`;
  watermark.style.transform = `translate(-${x}%, -${y}%)`; // keeps the whole address inside the frame
}
moveWatermark();
setInterval(moveWatermark, 8000);

function clock(seconds) {
  const total = Math.floor(seconds || 0);
  const parts = [Math.floor(total / 60) % 60, total % 60];
  if (total >= 3600) parts.unshift(Math.floor(total / 3600));
  return parts.map((part, i) => (i ? String(part).padStart(2, '0') : part)).join(':');
}

function drawTime(position) {
  time.textContent = `${clock(position)} / ${clock(video.duration)}`;
  const point = pointAt(position);
  seek.setAttribute('aria-valuetext', point ? `${time.textContent}, point ${point.number}, ${point.title}` : time.textContent);
}

let seeking = false;
video.addEventListener('loadedmetadata', () => { seek.max = video.duration; drawTime(0); drawTimeline(); });
video.addEventListener('timeupdate', () => {
  if (seeking) return;
  seek.value = video.currentTime;
  drawTime(video.currentTime);
});
seek.addEventListener('input', () => { seeking = true; drawTime(Number(seek.value)); showHint(Number(seek.value)); });
seek.addEventListener('change', () => { seeking = false; hint.hidden = true; video.currentTime = Number(seek.value); });

function togglePlay() {
  if (video.paused) video.play().catch(() => {});
  else video.pause();
}
toggle.addEventListener('click', togglePlay);
video.addEventListener('play', () => { toggle.textContent = 'Pause'; });
video.addEventListener('pause', () => { toggle.textContent = 'Play'; wake(); });
video.addEventListener('waiting', () => frame.classList.add('loading'));
for (const name of ['playing', 'pause', 'error']) {
  video.addEventListener(name, () => frame.classList.remove('loading'));
}

mute.addEventListener('click', () => { video.muted = !video.muted; });
video.addEventListener('volumechange', () => { mute.textContent = video.muted ? 'Unmute' : 'Mute'; });

function isFull() {
  return document.fullscreenElement === frame || frame.classList.contains('filled');
}
function drawFull() {
  full.textContent = isFull() ? 'Exit full screen' : 'Full screen';
}
function toggleFull() {
  if (document.fullscreenElement) {
    document.exitFullscreen();
  } else if (frame.requestFullscreen && !frame.classList.contains('filled')) {
    frame.requestFullscreen().catch(fill);
  } else {
    fill();
  }
}
// iPhones only allow full screen for a bare video, so fill the page with the frame instead.
function fill() {
  frame.classList.toggle('filled');
  drawFull();
}
full.addEventListener('click', toggleFull);
document.addEventListener('fullscreenchange', drawFull);
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && frame.classList.contains('filled')) fill();
});

// Controls fade while the video plays and return on any movement, touch or key press.
let idleTimer = null;
function wake() {
  frame.classList.remove('idle');
  clearTimeout(idleTimer);
  idleTimer = setTimeout(() => { if (!video.paused) frame.classList.add('idle'); }, 3000);
}
let wasIdle = false;
frame.addEventListener('pointerdown', () => { wasIdle = frame.classList.contains('idle'); wake(); });
frame.addEventListener('pointermove', wake);
frame.addEventListener('keydown', wake);
frame.addEventListener('focusin', wake);
video.addEventListener('click', () => {
  if (sessionId !== null && !wasIdle) togglePlay(); // the first tap only brings the controls back
});
frame.addEventListener('contextmenu', (event) => event.preventDefault());
