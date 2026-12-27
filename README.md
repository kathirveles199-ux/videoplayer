# Video player

A private video player that works like a training course. One admin uploads a video, divides it into numbered points, and shares it with chosen people under limits. It runs on your own Windows server. Google Drive keeps the original videos and the backups, and the server plays from a copy on its own disk. Built with Flask and SQLite.

## What it does

**Admin**

- Uploads a video of up to 10 GB. It goes to Google Drive in pieces and resumes after a dropped connection.
- Divides the video into points with start and end times, by pasting a list, typing times, or pressing **Next point starts here** while it plays. Points without a time stay hidden from viewers.
- Shares by Gmail address. One approval covers a period from a first day to a last day, with a number of full viewings (3 by default), a number of times each point can be watched (3 by default), a sign-in limit (20 by default) and download on or off. After the last day the person needs a new approval. Viewings and sign-ins already used still count then, so raise those limits if needed.
- Sees where and when each person stopped, how many times they watched each point, and every visit. This can be downloaded as CSV.

**Viewer**

- Signs in with Google and opens the link the admin sent.
- Sees the points beside the video and on its timeline, where watched points turn green. Long videos also show the points around the current moment above the timeline. A point is ticked once about 90% or more of it has been played. Skipping past it does not count.
- Completes one viewing when every point is ticked. The video closes after the permitted number of viewings.
- Can watch each point 3 times in total. Stopping partway and carrying on later is still one time, but replaying parts over and over uses it up as well. The player skips a used-up point, and the viewing can still be completed.
- Sees their own email address as a moving watermark.
- Has the video paused on leaving the screen, and is signed out after 2 minutes without activity. Playing video counts as activity, and playback carries on from the same place after signing in again.

## Setting up on Windows

You need Windows 10, 11 or Server 2019 or later (64-bit), administrator rights, and free disk space of at least twice the size of your videos.

### 1. Point the web address at the server

Use a subdomain such as `videos.example.com`, so that the website and email on the main domain are not affected.

1. In the router, find its internet (WAN) address and compare it with the one shown by searching "what is my IP" on the web. If they differ, your internet provider is sharing one address between customers, and nobody can reach the server from outside. Ask the provider for a public, static IP address.
2. Where the domain is managed, add an **A record** for the subdomain with that address. If the address changes from time to time, use the router's dynamic DNS name in a **CNAME record** instead.
3. Give the server a fixed address inside the office network, and in the router forward **TCP 80, TCP 443 and UDP 443** to it.

If the router already forwards 443 to another device, such as a camera recorder, leave that rule alone and use another port for the app. Forward **TCP 80, TCP 8443 and UDP 8443** to the server, each to the same port number, and answer `8443` when the script asks for the HTTPS port. The app's address is then `https://<your address>:8443`. Always share it with `:8443`, because without it a browser may open the other device. Port 80 must still be free, as the certificate is checked through it, unless you use a Cloudflare token as described below. Some office and public networks block 8443; viewers there can use mobile data.

If the DNS is on Cloudflare, set this record to "DNS only". [Cloudflare's terms](https://www.cloudflare.com/service-specific-terms-application-services/) do not allow serving video through its proxy or a public Cloudflare Tunnel without a paid video product.

#### If port 80 is blocked

Some internet providers block port 80. If the domain's DNS is on Cloudflare, the app can prove that the domain is yours through a DNS record instead, and then only the HTTPS port has to be forwarded. [Create an API token](https://developers.cloudflare.com/fundamentals/api/get-started/create-token/) in Cloudflare with only these rights:

| Permission | For |
| --- | --- |
| Zone, Zone, Read | Your domain only |
| Zone, DNS, Edit | Your domain only |

Type it only into the setup script, which keeps it hidden. Anyone who has it can change the domain's DNS, so never send it to anyone or show it in a photo. To stop using it, type `none` when the script asks for it, and delete it in Cloudflare.

### 2. Set up Google

In [Google Cloud](https://console.cloud.google.com/), in a project of the admin's:

1. Enable the **Google Drive API**.
2. Set up the consent screen for **External** users. Leave it in "Testing" for now, and under **Audience** add the admin and one viewer as test users.
3. Create an **OAuth client** of the type "Web application", with `https://<your address>/auth/callback` as an authorised redirect URI. With another port, include it: `https://<your address>:8443/auth/callback`. Keep the client ID and secret for the next step.

### 3. Install the app

1. Download this repository as a ZIP and extract it to `C:\VideoPlayer`, so that `C:\VideoPlayer\setup-windows.ps1` exists. Do not use a folder under `C:\Users`.
2. Open PowerShell with **Run as administrator** and run:

   ```
   powershell -ExecutionPolicy Bypass -File C:\VideoPlayer\setup-windows.ps1
   ```

3. Answer its questions: web address, HTTPS port, the Cloudflare token if you use one, the app's name, the admin's Google address, a contact email that is shown publicly, the Google client ID and secret, and the folder for videos and progress.

The script downloads Python and [Caddy](https://caddyserver.com/) into the app's folder and checks them, opens port 80 and the HTTPS port in Windows Firewall, turns off sleep and Fast Startup, and registers two tasks that start with Windows. Caddy gets and renews the HTTPS certificate by itself. With a Cloudflare token, [lego](https://go-acme.github.io/lego/) does that instead, from a third task. The script ends by checking the certificate and pointing out firewalls that may block the app.

### 4. Connect Drive

Open the web address, sign in as the admin, open **Owner dashboard** and press **Connect Google Drive**. Google warns that the app is not verified, because it is your own private app. Choose **Advanced** and continue. Viewers do not see that warning.

Then upload a short video, share it with a second Google account, and watch it from a phone on mobile data. That tests everything from outside the office.

### 5. Publish the Google app

In "Testing", Google [ends the Drive connection after 7 days](https://support.google.com/cloud/answer/15549945) and accepts only test users for anything beyond basic sign-in. Videos already copied to the server still play without Drive, but uploads and Drive backups stop until the admin connects it again.

**Publish app** stays disabled until the [Branding page](https://support.google.com/cloud/answer/15549049) is complete. The app has the pages Google asks for, open to anyone. Read them first and check that they are true for you. Then, while the server is on, fill in:

| Branding field | Value |
| --- | --- |
| App name | The name you gave the setup script |
| User support email, developer contact | The admin's or your own address |
| Authorised domain | Your main domain, such as `example.com`, without a port |
| Application home page | `https://<your address>/` |
| Privacy policy link | `https://<your address>/privacy` |
| Terms of service link | `https://<your address>/terms` |

Include the port in the links if you use one, such as `https://<your address>:8443/privacy`. Leave the logo empty, because a logo needs Google's review. Save, then press **Publish app** under **Audience**, and connect Drive once more, because the old connection still ends after 7 days.

Google's review ("verification") is [not needed below 100 users](https://support.google.com/cloud/answer/13464323). Without it, the admin sees the warning in step 4.

## Switching the server off and on

Shut Windows down as usual. After it is switched on, the app starts by itself, without anyone signing in to Windows.

- **Viewers** cannot watch while the server is off. They sign in again and carry on from where they stopped, losing at most about 10 seconds. That uses one of their sign-ins.
- **Uploads** that were cut off carry on when the admin chooses the same heading and file again within a week.
- **Copies from Drive** to the server's disk carry on by themselves.
- **Backups** of approvals, limits, points and progress are made at start-up and then every half hour if anything changed. One backup per day is kept for 14 days, in the `backups` folder of the data folder and in Google Drive. The dashboard shows the time of the last one.

### Restoring a backup

1. Set the app up on the new computer as above, then stop the tasks "VideoPlayer App" and "VideoPlayer Web" in Task Scheduler.
2. Extract the newest `video-app-backup-….zip` from Drive into the data folder, replacing the files there.
3. Start both tasks and connect Google Drive again. Videos are copied back from Drive by themselves.

## Updating

Replace the files in `C:\VideoPlayer` with the new version and run `setup-windows.ps1` again. Press Enter to keep each setting.

## If something does not work

- `app.log` and `web.log` in the data folder say what went wrong.
- If the address works in the office but not outside, check the port forwarding and the address in step 1. If it works outside but not in the office, the router does not loop back to itself; test with mobile data.
- If the certificate cannot be issued, port 80 is not reaching the server. See "If port 80 is blocked" in step 1. With a Cloudflare token, `certificate.log` in the data folder has the reason.
- If the script says the certificate is valid but the address does not open from outside, something in between blocks the HTTPS port: another firewall or antivirus on the server, the router, or the internet provider.

## Internet speed

Each person watching uses upload speed equal to the video's bitrate. A 6-hour video of 4 GB needs about 1.5 Mbps per viewer, and one of 8 GB about 3 Mbps. With 20 Mbps of upload, 3 people can watch either at once. MP4 (H.264) plays on every device.

## Settings

`setup-windows.ps1` writes these to `settings.env`, which must never be shared or committed.

| Variable | Needed | Purpose |
| --- | --- | --- |
| `OWNER_EMAIL` | Yes | Google address of the admin |
| `APP_SECRET_KEY` | Yes | Long random text that protects sign-ins; the script makes it |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Yes | Google OAuth credentials |
| `DOMAIN`, `DATA_DIR` | Yes | Web address, and the folder for videos and progress |
| `HTTPS_PORT` | No | 443 by default; another port, such as 8443, if the router sends 443 to another device |
| `APP_NAME` | No | Name shown to people. The Drive folder is always called AMMAN AUDIO LIBRARY |
| `CONTACT_EMAIL` | No | Contact address on the public privacy and terms pages |
| `CLOUDFLARE_API_TOKEN` | No | Gets the certificate through Cloudflare DNS instead of port 80 |
| `MAX_VIDEO_MB` | No | Largest upload, 10240 by default |

On Linux the app also runs with `gunicorn app:app`; set `DATABASE_PATH`, `HEADINGS_PATH`, `VIDEO_DIR` and `DAILY_BACKUP=1` yourself.

## Limits of the protection

This is access control, not DRM. It cannot stop screen recording, and a technical viewer can remove the watermark in their browser. The player enforces the limit on each point, so a technical viewer could get around that one; the number of full viewings, the approval period and the sign-in limit are enforced by the server. Someone who leaves a point unwatched has not completed a viewing, so the video stays open to them, but only for the points they have not used up.
