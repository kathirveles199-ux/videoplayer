import os,json,sqlite3,secrets,csv,io,re,threading,shutil,time,zipfile,tempfile
from pathlib import Path
from datetime import datetime,timezone,timedelta
from functools import wraps
from urllib.parse import quote
from flask import Flask,render_template,request,redirect,url_for,session,abort,flash,jsonify,send_from_directory,Response,make_response
from authlib.integrations.flask_client import OAuth
from werkzeug.utils import secure_filename
import requests
B=Path(__file__).resolve().parent; A=B/"audio_files"; A.mkdir(exist_ok=True)
BUNDLED_H=B/"headings.json"; H=Path(os.environ.get("HEADINGS_PATH",str(BUNDLED_H))); DB=Path(os.environ.get("DATABASE_PATH",str(B/"data"/"amman.sqlite3"))); DB.parent.mkdir(parents=True,exist_ok=True)
if not H.exists(): H.parent.mkdir(parents=True,exist_ok=True); shutil.copy(BUNDLED_H,H)
OWNER=os.getenv("OWNER_EMAIL","").lower().strip()
if not OWNER: raise RuntimeError("Set OWNER_EMAIL to the Google address of the person who runs this app.")
app=Flask(__name__); app.secret_key=os.environ.get("APP_SECRET_KEY")
if not app.secret_key: raise RuntimeError("Set APP_SECRET_KEY in Render Environment before starting.")
app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE="Lax",SESSION_COOKIE_SECURE=True,MAX_CONTENT_LENGTH=100*1024*1024)
oauth=OAuth(app); google=oauth.register(name="google",client_id=os.getenv("GOOGLE_CLIENT_ID"),client_secret=os.getenv("GOOGLE_CLIENT_SECRET"),server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",client_kwargs={"scope":"openid email profile"})
drive_oauth=oauth.register(name="drive_google",client_id=os.getenv("GOOGLE_CLIENT_ID"),client_secret=os.getenv("GOOGLE_CLIENT_SECRET"),server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",client_kwargs={"scope":"https://www.googleapis.com/auth/drive.file https://www.googleapis.com/auth/drive.readonly"})
ALLOWED={".mp3",".wav",".m4a",".ogg",".aac"}
# .mov is served as video/mp4 because browsers other than Safari reject video/quicktime.
VIDEO_TYPES={".mp4":"video/mp4",".m4v":"video/mp4",".mov":"video/mp4",".webm":"video/webm"}
MAX_VIDEO_BYTES=int(os.getenv("MAX_VIDEO_MB","10240"))*1024*1024
UPLOAD_CHUNK=8*1024*1024 # Drive requires a multiple of 256 KB
STREAM_CHUNK=4*1024*1024 # most one playback request returns, so access is rechecked throughout a video
MAX_POINTS=2000
APP_NAME=os.getenv("APP_NAME","").strip() or "AMMAN AUDIO LIBRARY" # shown to people; the Drive folder keeps its own name
CONTACT=os.getenv("CONTACT_EMAIL","").strip() # shown on the public pages
IDLE_SECONDS=120 # viewers are signed out after this long without playing or touching anything
SIGNINS=20 # sign-ins a new viewer gets unless the owner sets another number
items_lock=threading.Lock()
VIDEOS=Path(os.environ["VIDEO_DIR"]) if os.getenv("VIDEO_DIR") else None # where to keep copies to play from; without it, videos stream from Drive
if VIDEOS: VIDEOS.mkdir(parents=True,exist_ok=True)
BACKUPS=os.getenv("DAILY_BACKUP")=="1" # back up the database and titles on this server and in Drive
BACKUPS_KEPT=14 # days
SYNC_EVERY=64*1024*1024
def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def conn():
 c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; return c
def init():
 with conn() as c:
  c.executescript("""CREATE TABLE IF NOT EXISTS users(email TEXT PRIMARY KEY,name TEXT,status TEXT,created TEXT);
  CREATE TABLE IF NOT EXISTS shares(id INTEGER PRIMARY KEY,email TEXT,heading_id INTEGER,expires TEXT,max_sessions INTEGER,download_allowed INTEGER NOT NULL DEFAULT 0,active INTEGER,created TEXT,UNIQUE(email,heading_id));
  CREATE TABLE IF NOT EXISTS listens(id INTEGER PRIMARY KEY,email TEXT,heading_id INTEGER,started TEXT,last_update TEXT,duration REAL DEFAULT 0,position REAL DEFAULT 0,completed INTEGER DEFAULT 0);
  CREATE INDEX IF NOT EXISTS li_email ON listens(email); CREATE INDEX IF NOT EXISTS li_head ON listens(heading_id);
  CREATE TABLE IF NOT EXISTS app_settings(key TEXT PRIMARY KEY,value TEXT);
  CREATE TABLE IF NOT EXISTS drive_auth(id INTEGER PRIMARY KEY CHECK(id=1),token_json TEXT NOT NULL,folder_id TEXT,connected_email TEXT,updated TEXT);
  CREATE TABLE IF NOT EXISTS video_uploads(id TEXT PRIMARY KEY,heading_id INTEGER,url TEXT,size INTEGER,ext TEXT,created TEXT);
  CREATE TABLE IF NOT EXISTS points(id INTEGER PRIMARY KEY,heading_id INTEGER,number INTEGER,title TEXT,start REAL,end REAL);
  CREATE TABLE IF NOT EXISTS signins(id TEXT PRIMARY KEY,email TEXT,started TEXT,seen REAL,ended INTEGER DEFAULT 0);
  CREATE INDEX IF NOT EXISTS si_email ON signins(email);
  CREATE INDEX IF NOT EXISTS pt_head ON points(heading_id);
  CREATE TABLE IF NOT EXISTS progress(email TEXT,heading_id INTEGER,position REAL DEFAULT 0,updated TEXT,completions INTEGER DEFAULT 0,finished_at TEXT,cover TEXT DEFAULT '[]',PRIMARY KEY(email,heading_id));
  CREATE TABLE IF NOT EXISTS point_views(email TEXT,heading_id INTEGER,point_id INTEGER,times INTEGER,viewing INTEGER,last TEXT,PRIMARY KEY(email,heading_id,point_id));""")
  cols={r[1] for r in c.execute("PRAGMA table_info(shares)")}
  if "download_allowed" not in cols: c.execute("ALTER TABLE shares ADD COLUMN download_allowed INTEGER NOT NULL DEFAULT 0")
  if "max_views" not in cols: c.execute("ALTER TABLE shares ADD COLUMN max_views INTEGER DEFAULT 3")
  if "max_point_views" not in cols: c.execute("ALTER TABLE shares ADD COLUMN max_point_views INTEGER DEFAULT 3")
  if "played" not in {r[1] for r in c.execute("PRAGMA table_info(point_views)")}: c.execute("ALTER TABLE point_views ADD COLUMN played REAL DEFAULT 0")
  if "max_signins" not in {r[1] for r in c.execute("PRAGMA table_info(users)")}: c.execute(f"ALTER TABLE users ADD COLUMN max_signins INTEGER DEFAULT {SIGNINS}")
  for col in ("valid_from","valid_until"):
   if col not in {r[1] for r in c.execute("PRAGMA table_info(users)")}: c.execute(f"ALTER TABLE users ADD COLUMN {col} TEXT")
  if "duration" not in {r[1] for r in c.execute("PRAGMA table_info(video_uploads)")}: c.execute("ALTER TABLE video_uploads ADD COLUMN duration REAL")
  c.execute("INSERT OR IGNORE INTO users(email,name,status,created) VALUES(?,?,?,?)",(OWNER,"Owner","approved",now()))
  c.execute("UPDATE users SET status='approved' WHERE email=?",(OWNER,))
def drive_auth_row():
 with conn() as c:return c.execute("SELECT * FROM drive_auth WHERE id=1").fetchone()
def drive_access_token():
 r=drive_auth_row()
 if not r:return None
 tok=json.loads(r["token_json"]); exp=float(tok.get("expires_at",0) or 0)
 if exp and exp < datetime.now(timezone.utc).timestamp()+90:
  rr=requests.post("https://oauth2.googleapis.com/token",data={"client_id":os.getenv("GOOGLE_CLIENT_ID"),"client_secret":os.getenv("GOOGLE_CLIENT_SECRET"),"refresh_token":tok.get("refresh_token"),"grant_type":"refresh_token"},timeout=30)
  if not rr.ok: raise RuntimeError("Google Drive connection expired. Please reconnect Drive from the owner dashboard.")
  fresh=rr.json();tok.update(fresh);tok["refresh_token"]=tok.get("refresh_token") or fresh.get("refresh_token")
  with conn() as c:c.execute("UPDATE drive_auth SET token_json=?,updated=? WHERE id=1",(json.dumps(tok),now()))
 return tok.get("access_token")
def drive_request(method,url,**kwargs):
 token=drive_access_token()
 if not token:raise RuntimeError("Connect Google Drive first.")
 headers=kwargs.pop("headers",{});headers["Authorization"]="Bearer "+token
 return requests.request(method,url,headers=headers,timeout=120,**kwargs)
def ensure_drive_folder(token=None):
 r=drive_auth_row()
 if r and r["folder_id"]:return r["folder_id"]
 token=token or drive_access_token()
 q=requests.get("https://www.googleapis.com/drive/v3/files",headers={"Authorization":"Bearer "+token},params={"q":"name='AMMAN AUDIO LIBRARY' and mimeType='application/vnd.google-apps.folder' and trashed=false","fields":"files(id,name)","pageSize":10},timeout=30)
 q.raise_for_status();found=q.json().get("files",[])
 if found:fid=found[0]["id"]
 else:
  cr=requests.post("https://www.googleapis.com/drive/v3/files",headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},json={"name":"AMMAN AUDIO LIBRARY","mimeType":"application/vnd.google-apps.folder"},params={"fields":"id"},timeout=30);cr.raise_for_status();fid=cr.json()["id"]
 with conn() as c:c.execute("UPDATE drive_auth SET folder_id=?,updated=? WHERE id=1",(fid,now()))
 return fid
def items(): return json.loads(H.read_text(encoding="utf-8"))
def save(items_):
 # Write then swap, so a request reading at the same moment never sees a half-written file.
 tmp=H.with_name(f"{H.name}.{secrets.token_hex(4)}.tmp")
 with tmp.open("w",encoding="utf-8") as f:json.dump(items_,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno()) # survives the power going off
 for attempt in range(40):
  try:os.replace(tmp,H);return
  except PermissionError: # Windows refuses while another request is reading the file
   if attempt==39:raise
   time.sleep(0.05)
def item(h): return next((x for x in items() if x["id"]==h),None)
def is_video(x): return bool(x and x.get("kind")=="video" and x.get("drive_file_id"))
def link_file(h,file_id,ext,size=None,duration=None):
 """Point a heading at a Drive file, replacing whatever it held."""
 with items_lock:
  xs=items();x=next((x for x in xs if x["id"]==h),None)
  if not x:return False
  x["drive_file_id"]=file_id;x["audio"]="";x["kind"]="video" if ext in VIDEO_TYPES else "audio";x["ext"]=ext
  if size:x["size"]=int(size)
  else:x.pop("size",None)
  if duration:x["duration"]=duration
  else:x.pop("duration",None)
  save(xs)
 return True
def ist(s):
 try:return datetime.fromisoformat(s).astimezone(timezone(timedelta(hours=5,minutes=30))).strftime("%d-%m-%Y %I:%M %p")
 except:return s or "—"
IST=timezone(timedelta(hours=5,minutes=30))
def access(e):
 """'ok' inside the period the owner approved this person for; otherwise 'pending', 'early' or 'ended'."""
 if e==OWNER:return "ok",None
 with conn() as c:r=c.execute("SELECT * FROM users WHERE email=?",(e,)).fetchone()
 if not r or r["status"]!="approved" or not r["valid_until"]:return "pending",r
 today=datetime.now(IST).date().isoformat()
 return ("early" if r["valid_from"] and today<r["valid_from"] else "ended" if today>r["valid_until"] else "ok"),r
def no_access(state,r):
 return render_template("pending.html",state=state,first=day_text(r["valid_from"]) if r else None,last=day_text(r["valid_until"]) if r else None),403
def day_text(d):
 return datetime.strptime(d,"%Y-%m-%d").strftime("%d %b %Y") if d else ""
def read_period(form):
 """The approval period from a form as (first day, last day), or an error message. Both days are included, in Indian time."""
 today=datetime.now(IST).date().isoformat();first=form.get("valid_from") or today;last=form.get("valid_until") or ""
 try:first,last=[datetime.strptime(d,"%Y-%m-%d").date().isoformat() for d in (first,last)]
 except ValueError:return None,"Choose the last day this person may watch."
 if last<first or last<today:return None,"The last day must be today or later, and not before the first day."
 return (first,last),None
def begin_signin(e):
 """Record a sign-in and return its id, or None when the viewer has used all of theirs."""
 with conn() as c:
  c.execute("BEGIN IMMEDIATE")
  limit=c.execute("SELECT max_signins FROM users WHERE email=?",(e,)).fetchone()["max_signins"];used=c.execute("SELECT COUNT(*) n FROM signins WHERE email=?",(e,)).fetchone()["n"]
  if e!=OWNER and limit is not None and used>=limit:return None
  sid=secrets.token_urlsafe(24);c.execute("INSERT INTO signins(id,email,started,seen) VALUES(?,?,?,?)",(sid,e,now(),time.time()));return sid
def signin_state(e):
 """Return 'ok', 'idle' or 'none' for this browser's sign-in, and note that it is in use."""
 with conn() as c:
  r=c.execute("SELECT * FROM signins WHERE id=? AND email=? AND ended=0",(session.get("signin"),e)).fetchone()
  if not r:return "none"
  # The page signs out by itself on time. This backs it up, allowing for the page reporting activity only every 30 seconds.
  if e!=OWNER and time.time()-r["seen"]>IDLE_SECONDS+45:c.execute("UPDATE signins SET ended=1 WHERE id=?",(r["id"],));return "idle"
  # Loading more video is not activity: a paused player may still be filling its buffer.
  if request.endpoint!="video" and time.time()-r["seen"]>10:c.execute("UPDATE signins SET seen=? WHERE id=?",(time.time(),r["id"]))
 return "ok"
def sign_out(idle=False,back=None):
 with conn() as c:c.execute("UPDATE signins SET ended=1 WHERE id=?",(session.get("signin"),))
 session.clear()
 if back and re.fullmatch(r"/watch/\d+",back):session["next"]=back
 if idle:flash("You were signed out after 2 minutes without activity. Sign in to carry on from where you stopped.")
def approved(f):
 @wraps(f)
 def w(*a,**k):
  e=session.get("email")
  if not e:
   # Remember a shared watch link so that sign-in returns to it.
   if request.endpoint=="watch":session["next"]=request.path
   return redirect(url_for("login"))
  allowed,row=access(e)
  if allowed!="ok":return no_access(allowed,row)
  state=signin_state(e)
  if state!="ok":
   if request.method!="GET" or request.endpoint=="video":abort(401)
   sign_out(state=="idle",request.path);return redirect(url_for("login"))
  return f(*a,**k)
 return w
def owner(f):
 @wraps(f)
 @approved
 def w(*a,**k):
  if session["email"]!=OWNER:abort(403)
  return f(*a,**k)
 return w
@app.after_request
def secure(r):
 r.headers["X-Content-Type-Options"]="nosniff";r.headers["X-Frame-Options"]="DENY";r.headers["Cache-Control"]="no-store";return r
@app.context_processor
def names():return {"app_name":APP_NAME,"contact":CONTACT}
@app.route("/")
def home():
 # Google requires a home page that describes the app without signing in.
 return library() if session.get("email") else about()
@app.route("/about")
def about():return render_template("about.html")
@app.route("/privacy")
def privacy():return render_template("privacy.html")
@app.route("/terms")
def terms():return render_template("terms.html")
@approved
def library():
 q=request.args.get("q","").lower()
 with conn() as c:
  if session["email"]==OWNER: allowed={x["id"] for x in items()}
  else:
   allowed=set()
   videos={x["id"] for x in items() if is_video(x)}
   for s in c.execute("SELECT heading_id FROM shares WHERE email=? AND active=1",(session["email"],)).fetchall():
    # A fully watched video stays listed, so the person can see that they completed it.
    if can(s["heading_id"],session["email"]) or (s["heading_id"] in videos and share_live(s["heading_id"],session["email"])):allowed.add(s["heading_id"])
 rows=[]
 for x in items():
  if x["id"] in allowed and (not q or q in x["title"].lower()):
   sh=conn_share(session["email"],x["id"]) if session["email"]!=OWNER else None
   rows.append(dict(x,download_allowed=(session["email"]==OWNER or bool(sh and sh["download_allowed"])),watch=viewing(session["email"],x) if is_video(x) else None))
 return render_template("index.html",headings=rows,query=q,owner=session["email"]==OWNER)
@app.route("/login")
def login():return render_template("login.html",setup=not bool(os.getenv("GOOGLE_CLIENT_ID") and os.getenv("GOOGLE_CLIENT_SECRET")))
@app.route("/auth/google")
def auth_google():
 if not google:abort(503)
 return google.authorize_redirect(url_for("callback",_external=True,_scheme="https"))
@app.route("/auth/callback")
def callback():
 if session.pop("drive_linking",False):
  if session.get("email")!=OWNER:abort(403)
  token=drive_oauth.authorize_access_token()
  try:
   info=requests.get("https://www.googleapis.com/oauth2/v2/userinfo",headers={"Authorization":"Bearer "+token["access_token"]},timeout=20);info.raise_for_status();mail=info.json().get("email","").lower()
   if mail!=OWNER:abort(403)
   old=drive_auth_row();refresh=token.get("refresh_token") or (json.loads(old["token_json"]).get("refresh_token") if old else None)
   if not refresh:flash("Google did not return a refresh token. Reconnect Drive and approve access.");return redirect("/admin")
   token["refresh_token"]=refresh
   with conn() as c:c.execute("INSERT INTO drive_auth(id,token_json,connected_email,updated) VALUES(1,?,?,?) ON CONFLICT(id) DO UPDATE SET token_json=excluded.token_json,connected_email=excluded.connected_email,updated=excluded.updated",(json.dumps(token),mail,now()))
   ensure_drive_folder(token["access_token"]);flash("Google Drive connected. The AMMAN AUDIO LIBRARY folder is ready.")
  except Exception as e:flash("Drive connection could not be completed: "+str(e)[:220])
  return redirect("/admin")
 token=google.authorize_access_token();u=token.get("userinfo") or google.userinfo();e=(u.get("email") or "").lower()
 if not e or not u.get("email_verified"):abort(403)
 with conn() as c:
  c.execute("INSERT OR IGNORE INTO users(email,name,status,created) VALUES(?,?,?,?)",(e,u.get("name",e),"pending",now()))
  if e==OWNER:c.execute("UPDATE users SET status='approved',name=? WHERE email=?",(u.get("name","Owner"),e))
 after=session.get("next") or "/"
 session.clear();session["email"]=e;session["name"]=u.get("name",e)
 allowed,row=access(e)
 if allowed!="ok":return no_access(allowed,row)
 signin=begin_signin(e)
 if not signin:session.clear();return render_template("pending.html",limit=True,email=e),403
 session["signin"]=signin
 return redirect(after)
@app.route("/logout",methods=["POST"])
def logout():sign_out(request.form.get("idle")=="1",request.form.get("next"));return redirect("/login")
@app.route("/active",methods=["POST"])
@approved
def active():return "",204
def conn_share(e,h):
 with conn() as c:return c.execute("SELECT * FROM shares WHERE email=? AND heading_id=? AND active=1",(e,h)).fetchone()
def share_live(h,e):
 """The share exists and has not expired. Says nothing about the session limit."""
 s=conn_share(e,h);return bool(s and (not s["expires"] or s["expires"]>now()))
def can(h,e):
 if e==OWNER:return True
 if not share_live(h,e):return False
 s=conn_share(e,h)
 if is_video(item(h)):return bool(s) and (s["max_views"] is None or completions(e,h)<s["max_views"])
 with conn() as c:n=c.execute("SELECT COUNT(*) n FROM listens WHERE email=? AND heading_id=?",(e,h)).fetchone()["n"]
 return bool(s) and (s["max_sessions"] is None or n<s["max_sessions"])
@app.route("/audio/<int:h>")
@approved
def audio(h):
 x=next((x for x in items() if x["id"]==h),None)
 if not x or not x.get("drive_file_id") or is_video(x) or not can(h,session["email"]):abort(404)
 if x.get("drive_file_id"):
  try:
   # Authenticated server-side proxy; do not forward browser byte-range requests.
   upstream=drive_request("GET",f"https://www.googleapis.com/drive/v3/files/{x['drive_file_id']}",params={"alt":"media"},stream=True)
   if upstream.status_code != 200:abort(404)
   content_type=upstream.headers.get("Content-Type","audio/mpeg")
   if not content_type.startswith("audio/") and content_type != "application/octet-stream":content_type="audio/mpeg"
   headers={"Content-Type":content_type,"Content-Disposition":"inline; filename=protected-audio","Cache-Control":"private, no-store, no-cache, must-revalidate, max-age=0","Pragma":"no-cache","Expires":"0","X-Content-Type-Options":"nosniff","Referrer-Policy":"no-referrer","Accept-Ranges":"none"}
   return Response(upstream.iter_content(chunk_size=32*1024),status=200,headers=headers,direct_passthrough=True)
  except Exception:abort(404)
 abort(404)
# --- Points: a video is divided into numbered points, each ticked once it has really been played ---
def completions(e,h):
 with conn() as c:r=c.execute("SELECT completions FROM progress WHERE email=? AND heading_id=?",(e,h)).fetchone()
 return r["completions"] if r else 0
def points_of(x):
 """The points a viewer must complete. A video without timed points counts as a single point."""
 with conn() as c:ps=[dict(r) for r in c.execute("SELECT id,number,title,start,end FROM points WHERE heading_id=? AND start IS NOT NULL ORDER BY number",(x["id"],))]
 if not ps and x.get("duration"):ps=[{"id":0,"number":1,"title":x["title"],"start":0,"end":x["duration"]}]
 return ps
def point_at(ps,t):
 """The point being played at t, or the last one before it when t falls in a gap."""
 found=None
 for p in ps:
  if p["start"]<=t:found=p
 return found
def point_state(c,e,h,ps,viewing_no,limit):
 """How often each point was watched, which are used up, and which are done in this viewing.
 A used-up point is skipped by the player, so it counts as done: otherwise the viewing could never be completed."""
 rows={v["point_id"]:v for v in c.execute("SELECT * FROM point_views WHERE email=? AND heading_id=?",(e,h))}
 times={};closed=[];done=[]
 for p in ps:
  v=rows.get(p["id"]);times[p["id"]]=v["times"] if v else 0
  # Replaying most of a point again and again never completes it, so the time played is limited too, with room for rewinding.
  if v and limit is not None and (v["times"]>=limit or v["played"]>=limit*(p["end"]-p["start"])*1.5):closed.append(p["id"])
  if v and v["viewing"]==viewing_no or p["id"] in closed:done.append(p["id"])
 return {"times":times,"closed":closed,"ticked":done,"point_limit":limit}
def viewing(e,x):
 """Where one person stands with one video: completed viewings, and ticks in the viewing under way."""
 ps=points_of(x);h=x["id"];sh=conn_share(e,h)
 with conn() as c:
  r=c.execute("SELECT * FROM progress WHERE email=? AND heading_id=?",(e,h)).fetchone();done=r["completions"] if r else 0
  points=point_state(c,e,h,ps,done+1,None if e==OWNER or not sh else sh["max_point_views"])
 return {**points,"completions":done,"limit":None if e==OWNER or not sh else sh["max_views"],"total":len(ps),"position":r["position"] if r else 0,"updated":r["updated"] if r else None}
def setting(key,value=None):
 with conn() as c:
  if value is not None:c.execute("INSERT INTO app_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,value))
  r=c.execute("SELECT value FROM app_settings WHERE key=?",(key,)).fetchone()
 return r["value"] if r else None
# --- Running on your own server: videos play from this disk, and Drive keeps the originals and backups ---
def local_file(x):
 return VIDEOS/f"{x['drive_file_id']}{x['ext']}" if VIDEOS and is_video(x) else None
def has_local(x):
 """True once the whole video is on this disk. A copy still being made has another name."""
 f=local_file(x)
 return bool(f and x.get("size") and f.exists() and f.stat().st_size==x["size"])
def read_local(f,first,length):
 with f.open("rb") as src:
  src.seek(first)
  while length>0:
   data=src.read(min(256*1024,length))
   if not data:return
   length-=len(data);yield data
def fetch_copy(x):
 """Copy one video from Drive to this disk, carrying on from an earlier unfinished copy."""
 part=local_file(x).with_suffix(".copying");have=0
 if part.exists():
  # If the server was switched off during a copy, the last part of the file may not have reached the disk, so fetch it again.
  have=max(0,min(part.stat().st_size,x["size"])-SYNC_EVERY)
  with part.open("r+b") as out:out.truncate(have)
 if shutil.disk_usage(VIDEOS).free<x["size"]-have+1024**3:raise RuntimeError(f"Not enough disk space to copy '{x['title']}'.")
 if have<x["size"]:
  with drive_request("GET",f"https://www.googleapis.com/drive/v3/files/{x['drive_file_id']}",params={"alt":"media"},headers={"Range":f"bytes={have}-{x['size']-1}"},stream=True) as up:
   if up.status_code!=206:raise RuntimeError(f"Drive returned {up.status_code} while copying '{x['title']}'.")
   with part.open("ab") as out:
    unsynced=0
    for data in up.iter_content(chunk_size=1024*1024):
     out.write(data);unsynced+=len(data)
     if unsynced>=SYNC_EVERY//2:out.flush();os.fsync(out.fileno());unsynced=0
    out.flush();os.fsync(out.fileno())
 if part.stat().st_size!=x["size"]:raise RuntimeError(f"The copy of '{x['title']}' stopped early.")
 os.replace(part,local_file(x))
def sync_videos():
 xs=[x for x in items() if is_video(x)]
 with conn() as c:uploading={f"{r['id']}.upload" for r in c.execute("SELECT id FROM video_uploads")}
 # Remove copies of videos that have been replaced, and pieces of abandoned uploads.
 wanted={local_file(x).name for x in xs}|{local_file(x).with_suffix(".copying").name for x in xs}|uploading
 for f in VIDEOS.iterdir():
  # Leave recent files: an upload that has just finished may not be linked yet.
  if f.is_file() and f.name not in wanted and time.time()-f.stat().st_mtime>3600:
   try:f.unlink()
   except PermissionError:pass # Windows keeps a file that someone is watching; it goes next time
 for x in xs:
  if x.get("size") and not has_local(x):fetch_copy(x)
def make_backup(target):
 """Zip a consistent copy of the database and the titles, leaving out the key to the Drive account."""
 with tempfile.TemporaryDirectory() as tmp:
  copy=Path(tmp)/DB.name;src=sqlite3.connect(DB);dst=sqlite3.connect(copy)
  try:
   src.backup(dst);dst.execute("DELETE FROM drive_auth");dst.commit();dst.execute("VACUUM")
  finally:src.close();dst.close()
  with zipfile.ZipFile(target,"w",zipfile.ZIP_DEFLATED) as z:z.write(copy,DB.name);z.write(H,"headings.json")
def data_stamp(): return tuple(f.stat().st_mtime for f in (DB,H))
def back_up():
 """Keep one backup for each day, on this disk and in Drive, each replaced as the day goes on."""
 day=datetime.now().strftime("%Y-%m-%d");folder=DB.parent/"backups";folder.mkdir(exist_ok=True)
 f=folder/f"video-app-backup-{day}.zip";fresh=f.with_suffix(".new");make_backup(fresh);os.replace(fresh,f)
 for old in sorted(folder.glob("video-app-backup-*.zip"))[:-BACKUPS_KEPT]:old.unlink()
 if not drive_auth_row():raise RuntimeError("Backed up on this server only. Connect Google Drive to keep a copy there too.")
 data=f.read_bytes()
 up=drive_request("POST","https://www.googleapis.com/upload/drive/v3/files",params={"uploadType":"resumable","fields":"id"},headers={"Content-Type":"application/json; charset=UTF-8","X-Upload-Content-Type":"application/zip","X-Upload-Content-Length":str(len(data))},json={"name":f.name,"parents":[ensure_drive_folder()],"mimeType":"application/zip"});up.raise_for_status()
 done=drive_request("PUT",up.headers["Location"],headers={"Content-Type":"application/zip"},data=data);done.raise_for_status()
 # Only backups this app made are on this list, so nothing else in the folder can be deleted.
 made=json.loads(setting("backup_files") or "[]");made.append([day,done.json()["id"]])
 days=sorted({d for d,_ in made})[-BACKUPS_KEPT:];keep=[]
 for n,(d,file_id) in enumerate(made):
  if d in days and not any(later==d for later,_ in made[n+1:]):keep.append([d,file_id]);continue
  gone=drive_request("DELETE",f"https://www.googleapis.com/drive/v3/files/{file_id}")
  if not gone.ok and gone.status_code!=404:keep.append([d,file_id])
 setting("backup_files",json.dumps(keep));setting("last_backup",now())
def housekeeping():
 """Runs in the background: copies new videos within a minute, and backs up at start-up and then every half hour if anything changed."""
 waits={"copy":0,"backup":0};backed_up=None
 while True:
  for key,wanted,job,pause in (("copy",VIDEOS and drive_auth_row(),sync_videos,0),("backup",BACKUPS and backed_up!=data_stamp(),back_up,1800)):
   if not wanted or time.time()<waits[key]:continue
   try:
    job();problem="";waits[key]=time.time()+pause
   except Exception as e:app.logger.exception("Background %s failed",key);problem=str(e)[:300];waits[key]=time.time()+900
   if problem!=(setting(f"{key}_problem") or ""):setting(f"{key}_problem",problem)
   if key=="backup" and not problem:backed_up=data_stamp()
  time.sleep(30)
def add_span(spans,a,b):
 """Add the played stretch a-b to a sorted list of separate stretches."""
 out=[]
 for s,t in spans:
  if t<a or s>b:out.append([s,t])
  else:a=min(a,s);b=max(b,t)
 return sorted(out+[[a,b]])
def cut_span(spans,a,b):
 out=[]
 for s,t in spans:
  if s<a:out.append([s,min(t,a)])
  if t>b:out.append([max(s,b),t])
 return out
def covered(spans,a,b): return sum(max(0,min(t,b)-max(s,a)) for s,t in spans)
@app.route("/watch/<int:h>/progress",methods=["POST"])
@approved
def watch_progress(h):
 e=session["email"];x=item(h);d=request.get_json()
 if not is_video(x) or not (e==OWNER or share_live(h,e)):return jsonify(ok=False),403
 try:
  sid=int(d["id"]);position=max(0.0,float(d["position"]));played=[(float(a),float(b)) for a,b in d["played"]]
 except (KeyError,TypeError,ValueError):abort(400)
 played=[(a,b) for a,b in played if 0<=a<b] # also drops NaN
 ps=points_of(x)
 with conn() as c:
  c.execute("BEGIN IMMEDIATE") # two reports must not both count the same point
  s=c.execute("SELECT * FROM listens WHERE id=? AND email=? AND heading_id=?",(sid,e,h)).fetchone()
  if not s:return jsonify(ok=False),403
  # Nobody can have played more than the time that has passed since they pressed play.
  seconds=sum(b-a for a,b in played);elapsed=(datetime.now(timezone.utc)-datetime.fromisoformat(s["started"])).total_seconds()
  if s["duration"]+seconds>elapsed*1.05+5:
   app.logger.warning("Ignored impossible progress for video %s",h);played=[];seconds=0
  c.execute("INSERT OR IGNORE INTO progress(email,heading_id) VALUES(?,?)",(e,h))
  r=c.execute("SELECT * FROM progress WHERE email=? AND heading_id=?",(e,h)).fetchone()
  done=r["completions"];limit,point_limit=viewing_limits(c,e,h);finished=False;cover=json.loads(r["cover"])
  if limit is None or done<limit:
   for a,b in played:cover=add_span(cover,a,b)
   used=set(point_state(c,e,h,ps,done+1,point_limit)["closed"])
   for p in ps:
    length=p["end"]-p["start"];here=covered(played,p["start"],p["end"])
    if not here or p["id"] in used:continue
    c.execute("INSERT INTO point_views(email,heading_id,point_id,times,viewing,played) VALUES(?,?,?,0,0,?) ON CONFLICT(email,heading_id,point_id) DO UPDATE SET played=played+excluded.played",(e,h,p["id"],here))
    if covered(cover,p["start"],p["end"])<length-min(2,length*0.1):continue
    # Forget what was played of this point, so that playing it all again counts as another time.
    cover=cut_span(cover,p["start"],p["end"])
    c.execute("UPDATE point_views SET times=times+1,viewing=?,last=? WHERE email=? AND heading_id=? AND point_id=?",(done+1,now(),e,h,p["id"]))
   state=point_state(c,e,h,ps,done+1,point_limit)
   if played and ps and len(state["ticked"])==len(ps):
    finished=True;done+=1;cover=[]
    # With every point used up there is nothing left to watch.
    if len(state["closed"])==len(ps) and limit is not None:done=limit
  state=point_state(c,e,h,ps,done+1,point_limit)
  c.execute("UPDATE progress SET position=?,updated=?,completions=?,cover=?,finished_at=CASE WHEN ? THEN ? ELSE finished_at END WHERE email=? AND heading_id=?",(position,now(),done,json.dumps(cover),finished,now(),e,h))
  c.execute("UPDATE listens SET duration=duration+?,position=?,completed=MAX(completed,?),last_update=? WHERE id=?",(seconds,position,int(finished),now(),sid))
 return jsonify(ok=True,completions=done,limit=limit,finished=finished,**state)
def viewing_limits(c,e,h):
 """How many times this person may watch the whole video, and each point. None means no limit."""
 if e==OWNER:return None,None
 s=c.execute("SELECT max_views,max_point_views FROM shares WHERE email=? AND heading_id=?",(e,h)).fetchone();return (s["max_views"],s["max_point_views"]) if s else (None,None)
@app.route("/watch/<int:h>")
@approved
def watch(h):
 x=item(h);e=session["email"]
 # Same answer for "no such video" and "not shared with you".
 if not is_video(x) or not (e==OWNER or share_live(h,e)):return render_template("watch.html",video=None,reason="unavailable",email=e),403
 if not can(h,e):return render_template("watch.html",video=None,reason="limit",email=e,times=completions(e,h)),403
 sh=conn_share(e,h)
 return render_template("watch.html",video=x,email=e,owner=e==OWNER,points=points_of(x),state=viewing(e,x),download=e==OWNER or bool(sh["download_allowed"]),last_day=day_text(access(e)[1]["valid_until"]) if e!=OWNER else None)
def parse_range(value,size):
 """Return (first,last) for a single byte range, or None if it cannot be served."""
 m=re.fullmatch(r"bytes=(\d*)-(\d*)",(value or "").replace(" ",""))
 if not m or not (m[1] or m[2]):return None
 if m[1]:first=int(m[1]);last=int(m[2]) if m[2] else size-1
 else:first=max(0,size-int(m[2]));last=size-1
 last=min(last,size-1,first+STREAM_CHUNK-1)
 return (first,last) if first<=last else None
@app.route("/video/<int:h>/<int:sid>")
@approved
def video(h,sid):
 # sid is a visit from /listen/start (the owner may use 0). Approval, expiry, revocation and the
 # number of completed viewings are checked again for every few megabytes.
 e=session["email"];x=item(h)
 if not is_video(x) or not x.get("size") or not (e==OWNER or share_live(h,e)):abort(403)
 if e!=OWNER:
  a_minute_ago=(datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(timespec="seconds")
  with conn() as c:
   if not c.execute("SELECT 1 FROM listens WHERE id=? AND email=? AND heading_id=?",(sid,e,h)).fetchone():abort(403)
   # The last point is ticked just before it ends, so allow a minute to play it out.
   if not can(h,e) and not c.execute("SELECT 1 FROM progress WHERE email=? AND heading_id=? AND finished_at>?",(e,h,a_minute_ago)).fetchone():abort(403)
 # Browsers say what a request is for; refuse opening the address directly in a tab.
 if request.headers.get("Sec-Fetch-Dest","video")!="video":abort(403)
 span=parse_range(request.headers.get("Range"),x["size"])
 if not span:return Response(status=416,headers={"Content-Range":f"bytes */{x['size']}"})
 headers={"Content-Type":VIDEO_TYPES[x["ext"]],"Content-Length":str(span[1]-span[0]+1),"Content-Range":f"bytes {span[0]}-{span[1]}/{x['size']}","Accept-Ranges":"bytes","Content-Disposition":"inline","Referrer-Policy":"no-referrer"}
 if has_local(x):return Response(read_local(local_file(x),span[0],span[1]-span[0]+1),status=206,headers=headers,direct_passthrough=True)
 try:up=drive_request("GET",f"https://www.googleapis.com/drive/v3/files/{x['drive_file_id']}",params={"alt":"media"},headers={"Range":f"bytes={span[0]}-{span[1]}"},stream=True)
 except Exception:app.logger.exception("Drive video request failed");abort(502)
 if up.status_code!=206:
  app.logger.error("Drive returned %s for video %s",up.status_code,h);up.close();abort(502)
 resp=Response(up.iter_content(chunk_size=64*1024),status=206,headers=headers,direct_passthrough=True)
 resp.call_on_close(up.close);return resp
@app.route("/download/<int:h>")
@approved
def download_audio(h):
 e=session["email"]
 if e==OWNER: allowed=True
 else:
  sh=conn_share(e,h); allowed=bool(sh and sh["download_allowed"] and can(h,e))
 if not allowed: abort(403)
 x=next((x for x in items() if x["id"]==h),None)
 if not x or not x.get("drive_file_id"): abort(404)
 try:
  if has_local(x):body=read_local(local_file(x),0,x["size"])
  else:
   upstream=drive_request("GET",f"https://www.googleapis.com/drive/v3/files/{x['drive_file_id']}",params={"alt":"media"},stream=True)
   if upstream.status_code!=200: abort(404)
   body=upstream.iter_content(chunk_size=64*1024)
  ext=x.get("ext",".mp3");filename=(x.get("title") or f"recording-{h}").replace("/","-")+ext
  # Headers cannot carry Tamil text or dashes directly, so the real title goes in filename*.
  headers={"Content-Type":"application/octet-stream","Content-Disposition":f"attachment; filename=recording-{h}{ext}; filename*=UTF-8''{quote(filename,safe='')}","Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"}
  if x.get("size"):headers["Content-Length"]=str(x["size"])
  return Response(body,status=200,headers=headers,direct_passthrough=True)
 except Exception: abort(404)

@app.route("/listen/start",methods=["POST"])
@approved
def start():
 h=int(request.json.get("heading_id",0))
 with conn() as c:
  c.execute("BEGIN IMMEDIATE") # two tabs starting together must not both take the last session
  if not can(h,session["email"]):return jsonify(ok=False),403
  cur=c.execute("INSERT INTO listens(email,heading_id,started,last_update) VALUES(?,?,?,?)",(session["email"],h,now(),now()))
  return jsonify(ok=True,id=cur.lastrowid)
@app.route("/listen/update",methods=["POST"])
@approved
def update():
 d=request.get_json();sid=int(d.get("id",0));dur=max(0,min(float(d.get("duration",0)),36000));pos=max(0,float(d.get("position",0)))
 with conn() as c:
  r=c.execute("SELECT * FROM listens WHERE id=? AND email=?",(sid,session["email"])).fetchone()
  if not r:return jsonify(ok=False),404
  c.execute("UPDATE listens SET duration=MAX(duration,?),position=MAX(position,?),completed=MAX(completed,?),last_update=? WHERE id=?",(dur,pos,int(bool(d.get("completed"))),now(),sid))
 return jsonify(ok=True)
@app.route("/admin/drive/connect")
@owner
def drive_connect():
 session["drive_linking"]=True
 return drive_oauth.authorize_redirect(url_for("callback",_external=True,_scheme="https"),access_type="offline",prompt="consent",include_granted_scopes="true")
@app.route("/admin/drive/callback")
@owner
def drive_callback():
 token=drive_oauth.authorize_access_token()
 try:
  info=requests.get("https://www.googleapis.com/oauth2/v2/userinfo",headers={"Authorization":"Bearer "+token["access_token"]},timeout=20);info.raise_for_status();mail=info.json().get("email","").lower()
  if mail!=OWNER:abort(403)
  old=drive_auth_row();refresh=token.get("refresh_token") or (json.loads(old["token_json"]).get("refresh_token") if old else None)
  if not refresh:flash("Google did not return a refresh token. Disconnect the app in Google Account permissions and reconnect.");return redirect("/admin")
  token["refresh_token"]=refresh
  with conn() as c:c.execute("INSERT INTO drive_auth(id,token_json,connected_email,updated) VALUES(1,?,?,?) ON CONFLICT(id) DO UPDATE SET token_json=excluded.token_json,connected_email=excluded.connected_email,updated=excluded.updated",(json.dumps(token),mail,now()))
  ensure_drive_folder(token["access_token"]);flash("Google Drive connected. The AMMAN AUDIO LIBRARY folder is ready.")
 except Exception as e:
  flash("Drive connection could not be completed: "+str(e)[:220])
 return redirect("/admin")
@app.route("/admin/drive/disconnect",methods=["POST"])
@owner
def drive_disconnect():
 with conn() as c:c.execute("DELETE FROM drive_auth WHERE id=1")
 flash("Google Drive disconnected. Existing Drive audio links remain in your headings, but playback requires reconnecting.")
 return redirect("/admin")
@app.route("/admin")
@owner
def admin():
 with conn() as c:
  people=c.execute("SELECT u.*,(SELECT COUNT(*) FROM signins s WHERE s.email=u.email) used FROM users u ORDER BY status,created DESC").fetchall()
  shares=c.execute("SELECT * FROM shares ORDER BY created DESC").fetchall()
  timed={r["heading_id"]:r["n"] for r in c.execute("SELECT heading_id,COUNT(*) n FROM points WHERE start IS NOT NULL GROUP BY heading_id")}
  stats=c.execute("SELECT COUNT(*) sessions,COUNT(DISTINCT email) people,COALESCE(SUM(duration),0) seconds,COALESCE(AVG(duration),0) avg,COALESCE(SUM(completed),0) completed FROM listens").fetchone()
  aud=c.execute("SELECT heading_id,COUNT(*) sessions,COUNT(DISTINCT email) people,SUM(duration) seconds,AVG(duration) avg,MAX(started) last FROM listens GROUP BY heading_id ORDER BY seconds DESC").fetchall()
  usr=c.execute("SELECT email,COUNT(*) sessions,SUM(duration) seconds,MAX(started) last FROM listens GROUP BY email ORDER BY seconds DESC").fetchall()
  hist=c.execute("SELECT * FROM listens ORDER BY started DESC LIMIT 500").fetchall()
  daily_rows=c.execute("SELECT started,duration,completed FROM listens ORDER BY started DESC LIMIT 5000").fetchall()
 daily={}
 for row in daily_rows:
  try: day=datetime.fromisoformat(row["started"]).astimezone(timezone(timedelta(hours=5,minutes=30))).strftime("%d %b")
  except: day="Unknown"
  if day not in daily: daily[day]={"sessions":0,"minutes":0.0,"completed":0}
  daily[day]["sessions"]+=1; daily[day]["minutes"]+=float(row["duration"] or 0)/60; daily[day]["completed"]+=int(row["completed"] or 0)
 daily_items=list(daily.items())[::-1][-30:]
 labels=[x[0] for x in daily_items]; daily_sessions=[x[1]["sessions"] for x in daily_items]; daily_minutes=[round(x[1]["minutes"],1) for x in daily_items]
 dr=drive_auth_row()
 return render_template("admin.html",users=[dict(u,access=access(u["email"])[0],first=day_text(u["valid_from"]),last=day_text(u["valid_until"])) for u in people],today=datetime.now(IST).date().isoformat(),shares=shares,stats=stats,aud=aud,usr=usr,hist=hist,heads=items(),videos=[x for x in items() if is_video(x)],max_video_gb=round(MAX_VIDEO_BYTES/1073741824,1),timed=timed,local={x["id"] for x in items() if has_local(x)} if VIDEOS else None,backups=BACKUPS,last_backup=setting("last_backup"),copy_problem=setting("copy_problem"),backup_problem=setting("backup_problem"),titles={x["id"]:x["title"] for x in items()},ist=ist,owner_email=OWNER,drive_connected=bool(dr),drive_email=(dr["connected_email"] if dr else None),chart_labels=labels,chart_sessions=daily_sessions,chart_minutes=daily_minutes,top_audio_labels=[next((z["title"] for z in items() if z["id"]==r["heading_id"]),"Heading "+str(r["heading_id"])) for r in list(aud)[:10]],top_audio_minutes=[round(float(r["seconds"] or 0)/60,1) for r in list(aud)[:10]])

@app.route("/admin/reports/<kind>.csv")
@owner
def download_report(kind):
 allowed={"listening-history","audio-summary","user-summary"}
 if kind not in allowed: abort(404)
 output=io.StringIO(); w=csv.writer(output)
 with conn() as c:
  if kind=="listening-history":
   w.writerow(["User Gmail","Heading ID","Heading title","Started (IST)","Duration (minutes)","Last position (seconds)","Completed"])
   titlemap={x["id"]:x["title"] for x in items()}
   for r in c.execute("SELECT * FROM listens ORDER BY started DESC"):
    w.writerow([r["email"],r["heading_id"],titlemap.get(r["heading_id"],""),ist(r["started"]),round(float(r["duration"] or 0)/60,2),round(float(r["position"] or 0),1),"Yes" if r["completed"] else "No"])
  elif kind=="audio-summary":
   w.writerow(["Heading ID","Heading title","Sessions","Unique listeners","Total minutes","Average minutes per session","Latest start (IST)"])
   titlemap={x["id"]:x["title"] for x in items()}
   for r in c.execute("SELECT heading_id,COUNT(*) sessions,COUNT(DISTINCT email) people,SUM(duration) seconds,AVG(duration) avg,MAX(started) last FROM listens GROUP BY heading_id ORDER BY seconds DESC"):
    w.writerow([r["heading_id"],titlemap.get(r["heading_id"],""),r["sessions"],r["people"],round(float(r["seconds"] or 0)/60,2),round(float(r["avg"] or 0)/60,2),ist(r["last"])])
  else:
   w.writerow(["User Gmail","Sessions","Total listening minutes","Latest start (IST)"])
   for r in c.execute("SELECT email,COUNT(*) sessions,SUM(duration) seconds,MAX(started) last FROM listens GROUP BY email ORDER BY seconds DESC"):
    w.writerow([r["email"],r["sessions"],round(float(r["seconds"] or 0)/60,2),ist(r["last"])])
 resp=make_response("\ufeff"+output.getvalue());resp.headers["Content-Type"]="text/csv; charset=utf-8";resp.headers["Content-Disposition"]=f"attachment; filename=amman-{kind}.csv";return resp

@app.route("/admin/user",methods=["POST"])
@owner
def user_action():
 e=request.form["email"].lower();a=request.form["action"]
 if a=="signins":
  with conn() as c:c.execute("UPDATE users SET max_signins=? WHERE email=?",(request.form.get("max_signins",type=int),e))
  flash(f"Sign-in limit saved for {e}.");return redirect("/admin")
 if a=="delete":
  if e==OWNER:abort(400)
  with conn() as c:
   for table in ("users","shares","listens","signins","progress","point_views"):c.execute(f"DELETE FROM {table} WHERE email=?",(e,))
  flash(f"Everything recorded about {e} was deleted. Backups drop it as newer ones replace them.");return redirect("/admin")
 period=(None,None)
 if a=="approve":
  period,problem=read_period(request.form)
  if problem:flash(problem);return redirect("/admin")
  flash(f"{e} is approved from {day_text(period[0])} to {day_text(period[1])}.")
 with conn() as c:
  c.execute("UPDATE users SET status=?,valid_from=?,valid_until=? WHERE email=?",("approved" if a=="approve" else "rejected",*period,e))
  if a!="approve":c.execute("UPDATE shares SET active=0 WHERE email=?",(e,))
 return redirect("/admin")
@app.route("/admin/share",methods=["POST"])
@owner
def share():
 new=request.form.get("new_email","").strip().lower(); e=new or request.form.get("email","").strip().lower()
 if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",e) or e==OWNER:
  flash("Choose an approved user or type another person's Gmail address."); return redirect("/admin")
 selected=request.form.getlist("heading_ids") or ([request.form.get("heading_id")] if request.form.get("heading_id") else [])
 hs=[]
 for raw in selected:
  try: hs.append(int(raw))
  except (TypeError,ValueError): pass
 valid={x["id"] for x in items()}
 hs=sorted(set(h for h in hs if h in valid))
 if not hs:
  flash("Select at least one valid recording."); return redirect("/admin")
 mx=request.form.get("max_sessions") or None;views=request.form.get("max_views",type=int) or None;point_views=request.form.get("max_point_views",type=int) or None
 period=None
 if request.form.get("valid_until") or access(e)[0] in ("pending","ended"):
  period,problem=read_period(request.form)
  if problem:flash(problem);return redirect("/admin")
 with conn() as c:
  # Sharing with someone for a period is the owner's approval, so the link works the first time they sign in.
  if period:c.execute("""INSERT INTO users(email,name,status,created,valid_from,valid_until) VALUES(?,?,'approved',?,?,?)
  ON CONFLICT(email) DO UPDATE SET status='approved',valid_from=excluded.valid_from,valid_until=excluded.valid_until""",(e,e,now(),*period))
  if request.form.get("max_signins",type=int):c.execute("UPDATE users SET max_signins=? WHERE email=?",(request.form.get("max_signins",type=int),e))
  for h in hs:
   c.execute("""INSERT INTO shares(email,heading_id,expires,max_sessions,max_views,max_point_views,download_allowed,active,created) VALUES(?,?,?,?,?,?,?,1,?)
   ON CONFLICT(email,heading_id) DO UPDATE SET expires=excluded.expires,max_sessions=excluded.max_sessions,max_views=excluded.max_views,max_point_views=excluded.max_point_views,download_allowed=excluded.download_allowed,active=1,created=excluded.created""",(e,h,None,int(mx) if mx else None,views,point_views,1 if request.form.get("download_allowed")=="no" else 0,now()))
 flash(f"Permission saved for {e}: {len(hs)} item(s). Copy the link under Videos to send it.")
 return redirect("/admin")
@app.route("/admin/revoke/<int:sid>",methods=["POST"])
@owner
def revoke(sid):
 with conn() as c:c.execute("UPDATE shares SET active=0 WHERE id=?",(sid,))
 return redirect("/admin")
@app.route("/admin/title/<int:h>",methods=["POST"])
@owner
def title_one(h):
 t=request.form.get("title","").strip()
 with items_lock:
  xs=items()
  for x in xs:
   if x["id"]==h and t:x["title"]=t[:180]
  save(xs)
 flash("Heading title updated.");return redirect("/admin")
@app.route("/admin/titles",methods=["POST"])
@owner
def titles():
 with items_lock:
  xs=items()
  for x in xs:
   t=request.form.get("t"+str(x["id"]),"").strip()
   if t:x["title"]=t[:180]
  save(xs)
 return redirect("/admin")
@app.route("/admin/drive/files")
@owner
def drive_files():
 if not drive_auth_row():
  flash("Connect Google Drive before browsing files."); return redirect("/admin")
 try:
  folder=ensure_drive_folder()
  params={"q":f"'{folder}' in parents and trashed=false", "fields":"nextPageToken,files(id,name,mimeType,size,modifiedTime)", "pageSize":100, "orderBy":"name"}
  found=[]
  for _ in range(10):
   resp=drive_request("GET","https://www.googleapis.com/drive/v3/files",params=params);resp.raise_for_status()
   payload=resp.json()
   for f in payload.get("files",[]):
    name=f.get("name",""); mime=f.get("mimeType","")
    if mime.startswith("audio/") or Path(name).suffix.lower() in ALLOWED|set(VIDEO_TYPES):
     found.append(f)
   token=payload.get("nextPageToken")
   if not token: break
   params["pageToken"]=token
  linked={x.get("drive_file_id"):x["id"] for x in items() if x.get("drive_file_id")}
  return render_template("drive_files.html", files=found, heads=items(), linked=linked)
 except Exception as e:
  flash("Could not read Google Drive folder: "+str(e)[:220]); return redirect("/admin")

@app.route("/admin/drive/assign",methods=["POST"])
@owner
def drive_assign():
 fid=request.form.get("file_id","").strip(); h=request.form.get("heading_id",type=int)
 if not fid or not h: flash("Choose a Drive file and a heading."); return redirect(url_for("drive_files"))
 try:
  folder=ensure_drive_folder()
  check=drive_request("GET",f"https://www.googleapis.com/drive/v3/files/{fid}",params={"fields":"id,name,mimeType,parents,trashed,size"});check.raise_for_status(); meta=check.json()
  if meta.get("trashed") or folder not in meta.get("parents",[]): abort(400)
  ext=Path(meta.get("name","")).suffix.lower()
  if not (meta.get("mimeType","").startswith("audio/") or ext in ALLOWED or ext in VIDEO_TYPES):
   flash("Please select an audio or video file."); return redirect(url_for("drive_files"))
  if ext not in VIDEO_TYPES and ext not in ALLOWED: ext=".mp3"
  if not link_file(h,fid,ext,meta.get("size")): abort(404)
  flash(f"Drive file '{meta.get('name','recording')}' assigned to heading {h}.")
 except Exception as e:
  if getattr(e,"code",None): raise
  flash("Could not assign Drive file: "+str(e)[:200])
 return redirect(url_for("drive_files"))

@app.route("/admin/upload",methods=["POST"])
@owner
def upload():
 f=request.files.get("file");h=int(request.form["heading_id"]);x=next((x for x in items() if x["id"]==h),None)
 if not f or not x:return redirect("/admin")
 ext=Path(secure_filename(f.filename)).suffix.lower()
 if ext not in ALLOWED:flash("Unsupported audio type");return redirect("/admin")
 if not drive_auth_row():flash("Connect Google Drive before uploading. Audio is stored only in Google Drive; local storage is disabled.");return redirect("/admin")
 if drive_auth_row():
  try:
   folder=ensure_drive_folder();meta={"name":f"heading_{h:03d}{ext}","parents":[folder],"mimeType":f.mimetype or "application/octet-stream"}
   data=f.read()
   init_up=drive_request("POST","https://www.googleapis.com/upload/drive/v3/files",params={"uploadType":"resumable","fields":"id,name,mimeType"},headers={"Content-Type":"application/json; charset=UTF-8","X-Upload-Content-Type":meta["mimeType"],"X-Upload-Content-Length":str(len(data))},json=meta)
   init_up.raise_for_status();upload_url=init_up.headers.get("Location")
   if not upload_url:raise RuntimeError("Google Drive did not return an upload URL")
   up=drive_request("PUT",upload_url,headers={"Content-Type":meta["mimeType"],"Content-Length":str(len(data))},data=data);up.raise_for_status();link_file(h,up.json()["id"],ext,len(data))
  except Exception as e:flash("Drive upload failed: "+str(e)[:180]);return redirect("/admin")
 flash("Audio uploaded successfully.");return redirect("/admin")
def clean_seconds(v):
 """A number of seconds from the browser, or None if it is missing or nonsense."""
 try:v=round(float(v),2)
 except (TypeError,ValueError):return None
 return v if 0<=v<=172800 else None
@app.route("/admin/points/<int:h>")
@owner
def points_page(h):
 x=item(h)
 if not is_video(x):abort(404)
 with conn() as c:ps=[dict(r) for r in c.execute("SELECT id,title,start,end FROM points WHERE heading_id=? ORDER BY number",(h,))]
 return render_template("points.html",video=x,points=ps)
@app.route("/admin/points/<int:h>",methods=["POST"])
@owner
def points_save(h):
 d=request.get_json();rows=d.get("points");duration=clean_seconds(d.get("duration"))
 if not is_video(item(h)):abort(404)
 if not duration:return jsonify(ok=False,error="Wait for the video to load, then save again."),400
 if not isinstance(rows,list) or len(rows)>MAX_POINTS:return jsonify(ok=False,error=f"A video can have up to {MAX_POINTS} points."),400
 clean=[];last=None
 for n,p in enumerate(rows,1):
  title=str(p.get("title") or "").strip()[:180] or f"Point {n}";start=clean_seconds(p.get("start"));end=clean_seconds(p.get("end"))
  if start is None and end is not None:return jsonify(ok=False,row=n,error=f"Point {n} has an end time but no start time."),400
  if start is not None:
   if end is None or end<=start:return jsonify(ok=False,row=n,error=f"Point {n} must end after it starts."),400
   if end>duration+1:return jsonify(ok=False,row=n,error=f"Point {n} ends after the video does."),400
   if last and start<last[1]:return jsonify(ok=False,row=n,error=f"Point {n} starts before point {last[0]} ends."),400
   end=min(end,duration);last=(n,end)
  clean.append((p.get("id"),n,title,start,end))
 with conn() as c:
  known={r["id"] for r in c.execute("SELECT id FROM points WHERE heading_id=?",(h,))};kept=set()
  for pid,n,title,start,end in clean:
   # Keep the id of an edited point, so that what people have already watched stays with it.
   if pid in known and pid not in kept:c.execute("UPDATE points SET number=?,title=?,start=?,end=? WHERE id=?",(n,title,start,end,pid));kept.add(pid)
   else:kept.add(c.execute("INSERT INTO points(heading_id,number,title,start,end) VALUES(?,?,?,?,?)",(h,n,title,start,end)).lastrowid)
  for gone in known-kept:c.execute("DELETE FROM points WHERE id=?",(gone,));c.execute("DELETE FROM point_views WHERE heading_id=? AND point_id=?",(h,gone))
  saved=[dict(r) for r in c.execute("SELECT id,title,start,end FROM points WHERE heading_id=? ORDER BY number",(h,))]
 with items_lock:
  xs=items()
  for x in xs:
   if x["id"]==h:x["duration"]=duration
  save(xs)
 return jsonify(ok=True,points=saved)
def clock(t):
 t=int(t or 0);return f"{t//3600}:{t//60%60:02d}:{t%60:02d}"
def stopped_at(ps,t):
 p=point_at(ps,t);return f"{p['number']} · {p['title']}" if p else "—"
@app.route("/admin/progress/<int:h>")
@owner
def progress_page(h):
 x=item(h)
 if not is_video(x):abort(404)
 ps=points_of(x);e=request.args.get("email","").lower()
 with conn() as c:
  people=[r["email"] for r in c.execute("SELECT email FROM shares WHERE heading_id=? UNION SELECT email FROM progress WHERE heading_id=? ORDER BY 1",(h,h)) if r["email"]!=OWNER]
  views={r["point_id"]:r for r in c.execute("SELECT * FROM point_views WHERE email=? AND heading_id=?",(e,h))}
  visits=c.execute("SELECT * FROM listens WHERE email=? AND heading_id=? ORDER BY id DESC LIMIT 200",(e,h)).fetchall()
 rows=[dict(viewing(p,x),email=p) for p in people]
 return render_template("progress.html",video=x,rows=rows,points=ps,person=e if e in people else None,views=views,visits=visits,ist=ist,clock=clock,stopped=lambda t:stopped_at(ps,t))
@app.route("/admin/progress/<int:h>.csv")
@owner
def progress_csv(h):
 x=item(h)
 if not is_video(x):abort(404)
 ps=points_of(x);output=io.StringIO();w=csv.writer(output)
 w.writerow(["User Gmail","Full viewings completed","Last stopped at","Last stopped on (IST)","Point","Title","Times watched","Last watched (IST)"])
 # A title or address beginning with = + - @ would otherwise run as a formula in Excel.
 safe=lambda v:"'"+v if v[:1] in "=+-@" else v
 with conn() as c:
  for r in c.execute("SELECT * FROM progress WHERE heading_id=? AND email<>? ORDER BY email",(h,OWNER)).fetchall():
   views={v["point_id"]:v for v in c.execute("SELECT * FROM point_views WHERE email=? AND heading_id=?",(r["email"],h))}
   for p in ps:
    v=views.get(p["id"]);w.writerow([safe(r["email"]),r["completions"],clock(r["position"]),ist(r["updated"]),p["number"],safe(p["title"]),v["times"] if v else 0,ist(v["last"]) if v else ""])
 resp=make_response("\ufeff"+output.getvalue());resp.headers["Content-Type"]="text/csv; charset=utf-8";resp.headers["Content-Disposition"]=f"attachment; filename=video-{h}-progress.csv";return resp
def upload_row(uid):
 with conn() as c:return c.execute("SELECT * FROM video_uploads WHERE id=?",(uid,)).fetchone()
def upload_reply(u,up):
 """Turn Drive's answer to a resumable-upload request into progress for the browser."""
 if up.status_code==308:
  m=re.fullmatch(r"bytes=0-(\d+)",up.headers.get("Range",""));return jsonify(ok=True,done=False,offset=int(m[1])+1 if m else 0)
 if up.status_code in (200,201):
  file_id=up.json()["id"];piece=VIDEOS/f"{u['id']}.upload" if VIDEOS else None
  # The upload was also written to this disk, so it does not need to be fetched back from Drive.
  if piece and piece.exists() and piece.stat().st_size==u["size"]:os.replace(piece,VIDEOS/f"{file_id}{u['ext']}")
  link_file(u["heading_id"],file_id,u["ext"],u["size"],u["duration"])
  with conn() as c:c.execute("DELETE FROM video_uploads WHERE id=?",(u["id"],))
  return jsonify(ok=True,done=True,offset=u["size"],watch=url_for("watch",h=u["heading_id"]))
 app.logger.error("Drive upload returned %s: %s",up.status_code,up.text[:300])
 return jsonify(ok=False,error=f"Google Drive refused the upload ({up.status_code})."),502
@app.route("/admin/video/start",methods=["POST"])
@owner
def video_upload_start():
 d=request.get_json();h=int(d.get("heading_id") or 0);size=int(d.get("size") or 0);ext=Path(str(d.get("name",""))).suffix.lower()
 if not item(h):return jsonify(ok=False,error="Choose a heading."),400
 if ext not in VIDEO_TYPES:return jsonify(ok=False,error="Use an MP4, M4V, MOV or WebM video."),400
 if not 0<size<=MAX_VIDEO_BYTES:return jsonify(ok=False,error=f"Videos can be up to {MAX_VIDEO_BYTES//1048576} MB."),400
 if not drive_auth_row():return jsonify(ok=False,error="Connect Google Drive before uploading."),409
 duration=clean_seconds(d.get("duration"))
 # Choosing the same file again carries on an upload that was cut off, for example by the server being switched off.
 with conn() as c:earlier=c.execute("SELECT * FROM video_uploads WHERE heading_id=? AND size=? AND ext=? AND duration IS ? ORDER BY created DESC",(h,size,ext,duration)).fetchone()
 if earlier:
  try:
   if drive_request("PUT",earlier["url"],headers={"Content-Range":f"bytes */{size}","Content-Length":"0"}).status_code in (200,201,308):return jsonify(ok=True,id=earlier["id"],chunk=UPLOAD_CHUNK,resume=True)
  except requests.RequestException:app.logger.exception("Could not check an earlier upload")
  with conn() as c:c.execute("DELETE FROM video_uploads WHERE id=?",(earlier["id"],))
 try:
  up=drive_request("POST","https://www.googleapis.com/upload/drive/v3/files",params={"uploadType":"resumable","fields":"id"},headers={"Content-Type":"application/json; charset=UTF-8","X-Upload-Content-Type":VIDEO_TYPES[ext],"X-Upload-Content-Length":str(size)},json={"name":f"heading_{h:03d}{ext}","parents":[ensure_drive_folder()],"mimeType":VIDEO_TYPES[ext]})
  up.raise_for_status();url=up.headers["Location"]
 except Exception:
  app.logger.exception("Could not start Drive upload");return jsonify(ok=False,error="Google Drive did not accept the upload. Try reconnecting Drive."),502
 uid=secrets.token_urlsafe(16);week_ago=(datetime.now(timezone.utc)-timedelta(days=7)).isoformat()
 with conn() as c:
  c.execute("DELETE FROM video_uploads WHERE created<?",(week_ago,)) # Drive drops unfinished uploads after a week
  c.execute("INSERT INTO video_uploads(id,heading_id,url,size,ext,created,duration) VALUES(?,?,?,?,?,?,?)",(uid,h,url,size,ext,now(),duration))
 return jsonify(ok=True,id=uid,chunk=UPLOAD_CHUNK)
@app.route("/admin/video/<uid>/chunk",methods=["POST"])
@owner
def video_upload_chunk(uid):
 u=upload_row(uid)
 if not u:abort(404)
 offset=request.args.get("offset",-1,type=int);length=request.content_length or 0
 if offset<0 or not 0<length<=UPLOAD_CHUNK or offset+length>u["size"]:abort(400)
 data=request.get_data()
 if VIDEOS:
  piece=VIDEOS/f"{uid}.upload"
  try:
   with piece.open("r+b" if piece.exists() else "wb") as f:f.seek(offset);f.write(data);f.flush();os.fsync(f.fileno())
  except OSError:
   # Drive still gets the file, and the background copy tries again later.
   app.logger.exception("Could not write the upload to this disk");piece.unlink(missing_ok=True)
 try:return upload_reply(u,drive_request("PUT",u["url"],headers={"Content-Range":f"bytes {offset}-{offset+len(data)-1}/{u['size']}"},data=data))
 except requests.RequestException:app.logger.exception("Drive upload chunk failed");return jsonify(ok=False,error="Lost contact with Google Drive."),502
@app.route("/admin/video/<uid>/status")
@owner
def video_upload_status(uid):
 u=upload_row(uid)
 if not u:abort(404)
 try:return upload_reply(u,drive_request("PUT",u["url"],headers={"Content-Range":f"bytes */{u['size']}","Content-Length":"0"}))
 except requests.RequestException:app.logger.exception("Drive upload status failed");return jsonify(ok=False,error="Lost contact with Google Drive."),502
@app.route("/admin/detach/<int:h>",methods=["POST"])
@owner
def detach(h):
 with items_lock:
  xs=items()
  for x in xs:
   if x["id"]==h:x["audio"]=""
  save(xs)
 return redirect("/admin")
@app.route("/health")
def health():return "ok"
init()
if VIDEOS or BACKUPS: threading.Thread(target=housekeeping,daemon=True).start()
