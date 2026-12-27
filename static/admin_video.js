document.querySelectorAll('.copy-link').forEach((button) => {
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(button.dataset.link);
      button.textContent = 'Copied';
    } catch {
      button.textContent = 'Copy failed';
    }
    setTimeout(() => { button.textContent = 'Copy link'; }, 2000);
  });
});

const videoForm = document.getElementById('videoForm');
const videoFile = document.getElementById('videoFile');
const videoButton = document.getElementById('videoButton');
const videoProgress = document.getElementById('videoProgress');
const videoStatus = document.getElementById('videoStatus');
let uploading = false;

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function readReply(response) {
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || `The server answered ${response.status}.`);
  return body;
}

// Returns the length in seconds, 0 if this browser cannot show the file, or null if unsure.
// Some phones record in formats that most browsers cannot show (HEVC .mov files).
function measure(file) {
  return new Promise((resolve) => {
    const probe = document.createElement('video');
    const url = URL.createObjectURL(file);
    const finish = (seconds) => { clearTimeout(timer); URL.revokeObjectURL(url); resolve(seconds); };
    const timer = setTimeout(() => finish(null), 10000);
    probe.preload = 'metadata';
    probe.onloadedmetadata = () => finish(probe.videoWidth > 0 ? probe.duration : 0);
    probe.onerror = () => finish(0);
    probe.src = url;
  });
}

async function uploadVideo(file, headingId, duration) {
  const started = await readReply(await fetch('/admin/video/start', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({heading_id: headingId, name: file.name, size: file.size, duration}),
  }));
  let offset = 0;
  let failures = 0;
  let askFirst = Boolean(started.resume); // Drive knows how much of an earlier upload arrived
  for (;;) {
    try {
      const reply = failures || askFirst
        ? await readReply(await fetch(`/admin/video/${started.id}/status`))
        : await readReply(await fetch(`/admin/video/${started.id}/chunk?offset=${offset}`, {
          method: 'POST',
          headers: {'Content-Type': 'application/octet-stream'},
          body: file.slice(offset, offset + started.chunk),
        }));
      failures = 0;
      askFirst = false;
      offset = reply.offset;
      videoProgress.value = (offset / file.size) * 100;
      videoStatus.textContent = `Uploading… ${Math.floor(videoProgress.value)}%`;
      if (reply.done) return;
    } catch (error) {
      failures += 1;
      if (failures > 5) throw error;
      videoStatus.textContent = 'Connection problem. Retrying…';
      await wait(1000 * 2 ** (failures - 1));
    }
  }
}

videoForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (uploading) return;
  const file = videoFile.files[0];
  uploading = true;
  videoButton.disabled = true;
  try {
    videoStatus.textContent = 'Checking the video…';
    const duration = await measure(file);
    const warning = duration !== 0 ? '' : ' This browser could not play the file, so some viewers may not be able to either. MP4 (H.264) is safest.';
    videoProgress.value = 0;
    videoProgress.hidden = false;
    await uploadVideo(file, Number(document.getElementById('videoHeading').value), duration || null);
    videoStatus.textContent = `Uploaded.${warning} Reload this page to add its points and share it.`;
  } catch (error) {
    videoStatus.textContent = `Upload stopped: ${error.message} Choose the same heading and file again to carry on from there.`;
  } finally {
    uploading = false;
    videoButton.disabled = false;
  }
});

window.addEventListener('beforeunload', (event) => {
  if (uploading) event.preventDefault();
});
