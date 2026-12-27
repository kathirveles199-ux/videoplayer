// Signs a viewer out after 2 minutes without activity. Playing video or audio counts as activity.
const IDLE_MS = 120000;
const WARN_MS = 90000;
let lastActive = Date.now();
let lastTold = Date.now();
let leaving = false;

const warning = document.createElement('div');
warning.className = 'idle-warning notice';
warning.setAttribute('role', 'alert');
warning.hidden = true;
document.body.append(warning);

async function signOut() {
  leaving = true;
  const body = new URLSearchParams({idle: '1', next: location.pathname});
  // Following the redirect here would use up the message meant for the sign-in page.
  await fetch('/logout', {method: 'POST', body, redirect: 'manual'}).catch(() => {});
  location.replace('/login');
}

function checkIdle() {
  if (leaving) return;
  const time = Date.now();
  if ([...document.querySelectorAll('video, audio')].some((media) => !media.paused && !media.ended)) lastActive = time;
  const idle = time - lastActive;
  if (idle >= IDLE_MS) {
    signOut();
    return;
  }
  warning.hidden = idle < WARN_MS;
  warning.textContent = `Are you still there? You will be signed out in ${Math.ceil((IDLE_MS - idle) / 1000)} seconds.`;
  if (lastActive > lastTold && time - lastTold >= 30000) {
    lastTold = time;
    fetch('/active', {method: 'POST'}).catch(() => {});
  }
}

for (const name of ['pointerdown', 'pointermove', 'keydown', 'scroll', 'touchstart']) {
  document.addEventListener(name, () => {
    // After a locked phone wakes, the first touch must not undo an idle time already passed.
    if (Date.now() - lastActive < IDLE_MS) lastActive = Date.now();
  }, {passive: true, capture: true});
}
setInterval(checkIdle, 1000);
document.addEventListener('visibilitychange', checkIdle);
