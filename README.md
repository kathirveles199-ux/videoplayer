# Video player

A private video player that works like a training course. One admin uploads a video, divides it into numbered points, and shares it with chosen people under limits. Built with Flask and SQLite. Media is stored in the admin's Google Drive.

## What it does

**Admin**

- Uploads a video of up to 10 GB. It goes to Google Drive in pieces and resumes after a dropped connection.
- Divides the video into points with start and end times, by pasting a list, typing times, or pressing **Next point starts here** while it plays. Points without a time stay hidden from viewers.
- Shares by Gmail address, with an expiry date, a number of full viewings (3 by default), a sign-in limit (20 by default) and download on or off.
- Sees where and when each person stopped, how many times they watched each point, and every visit. This can be downloaded as CSV.

**Viewer**

- Signs in with Google and opens the link the admin sent.
- Sees the points beside the video. A point is ticked once about 90% or more of it has been played. Skipping past it does not count.
- Completes one viewing when every point is ticked. The video closes after the permitted number of viewings.
- Sees their own email address as a moving watermark.
- Has the video paused on leaving the screen, and is signed out after 2 minutes without activity. Playing video counts as activity, and playback carries on from the same place after signing in again.

## Settings

| Variable | Needed | Purpose |
| --- | --- | --- |
| `OWNER_EMAIL` | Yes | Google address of the admin |
| `APP_SECRET_KEY` | Yes | Long random text that protects sign-ins |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Yes | Google OAuth credentials |
| `DATABASE_PATH` | On a server | Where to keep the database, on storage that survives restarts |
| `HEADINGS_PATH` | On a server | Where to keep titles and Drive links, on the same storage |
| `MAX_VIDEO_MB` | No | Largest upload, 10240 by default |

Never commit any of these values.

## Deploying on Render

1. Create a web service from this repository. Build command: `pip install -r requirements.txt`. Start command: `gunicorn app:app`.
2. Use a paid instance and add a persistent disk mounted at `/var/data`. Free instances cannot have one, and lose approvals, limits, points and progress whenever they stop.
3. Set the variables above, with `DATABASE_PATH=/var/data/amman.sqlite3` and `HEADINGS_PATH=/var/data/headings.json`.
4. In Google Cloud, enable the Google Drive API and create an OAuth client for a web application. Add `https://<your domain>/auth/callback` as an authorised redirect URI, once for the Render address and once for your own domain.
5. Sign in as the admin, open **Owner dashboard**, and connect Google Drive.

Run a single instance: the database is a local file. Every minute watched passes through the server, so check the host's bandwidth price before sharing a long video widely.

## Limits of the protection

This is access control, not DRM. It cannot stop screen recording, and a technical viewer can remove the watermark in their browser. Someone who leaves a point unwatched has not completed a viewing, so the video stays open to them; the progress report shows how often each point was watched.
