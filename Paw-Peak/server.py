import os, json, sqlite3, secrets, hashlib, hmac, time, re, base64, binascii
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from http.cookies import SimpleCookie
from datetime import datetime, timedelta
import threading
ROOT=Path(__file__).resolve().parent
DB=ROOT/'community.sqlite3'
OWNER=os.environ.get('PAW_OWNER_PASSWORD')
if not OWNER: raise SystemExit('Set PAW_OWNER_PASSWORD before starting.')
SECURE=os.environ.get('PAW_HTTPS')=='1'
MAX_PHOTO=5*1024*1024
def save_photo(c, value):
 if not value: return ''
 m=re.fullmatch(r'data:image/(jpeg|png|webp|gif);base64,([A-Za-z0-9+/=]+)',value)
 if not m: raise ValueError('Invalid photo')
 kind=m[1]; raw=base64.b64decode(m[2],validate=True)
 if not 0<len(raw)<=MAX_PHOTO: raise ValueError('Photo too large')
 valid={'jpeg':raw.startswith(bytes.fromhex('ffd8ff')), 'png':raw.startswith(bytes.fromhex('89504e470d0a1a0a')), 'gif':raw[:6] in (b'GIF87a',b'GIF89a'), 'webp':raw[:4]==b'RIFF' and raw[8:12]==b'WEBP'}
 if not valid[kind]: raise ValueError('Invalid image format')
 ident=secrets.token_hex(16); c.execute('INSERT INTO photos VALUES(?,?,?)',(ident,'image/'+kind,raw)); return '/media/'+ident
def db():
 c=sqlite3.connect(DB,timeout=10); c.row_factory=sqlite3.Row; return c
def stamp(): return datetime.now().isoformat(timespec='seconds')
def hashpw(p,s): return hashlib.scrypt(p.encode(),salt=bytes.fromhex(s),n=16384,r=8,p=1).hex()
with db() as c:
 c.executescript('CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE,name TEXT,city TEXT,salt TEXT,pw TEXT,joined TEXT,premium INTEGER DEFAULT 0); CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,uid TEXT,expiry INTEGER); CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY,v TEXT); CREATE TABLE IF NOT EXISTS logs(who TEXT,action TEXT,time TEXT); CREATE TABLE IF NOT EXISTS attempts(ip TEXT,t INTEGER);')
 c.execute('CREATE TABLE IF NOT EXISTS photos(id TEXT PRIMARY KEY,mime TEXT,data BLOB)')
 c.execute('CREATE TABLE IF NOT EXISTS profiles(uid TEXT PRIMARY KEY, data TEXT)')
 c.execute('CREATE TABLE IF NOT EXISTS rooms(id TEXT PRIMARY KEY, name TEXT, creator TEXT, private INTEGER)')
 c.execute('CREATE TABLE IF NOT EXISTS memberships(uid TEXT, room TEXT, muted INTEGER DEFAULT 0, PRIMARY KEY(uid,room))')
 for rid,title in [('general','General'),('dogs','Dog lovers'),('cats','Cat lovers'),('help','Lost & found help')]: c.execute('INSERT OR IGNORE INTO rooms VALUES(?,?,?,0)',(rid,title,'owner'))
 for k in ['posts','chat','bin','places']: c.execute('INSERT OR IGNORE INTO state VALUES(?,?)',(k,'[]'))
 def seed():
  return [{'id':'s1','type':'Lost','title':'Missing: Milo','location':'Nicosia','description':'Illustrative example report.','author':'Demo community','likes':[],'comments':[],'photo':''},{'id':'s2','type':'Adopt me','title':'A home for Luna','location':'Larnaca','description':'Illustrative example listing.','author':'Demo shelter','likes':[],'comments':[],'photo':''}]
 if not c.execute("SELECT 1 FROM state WHERE k='seeded'").fetchone():
  c.execute("UPDATE state SET v=? WHERE k='posts'",(json.dumps(seed()),));c.execute("INSERT INTO state VALUES('seeded','true')")
def load(c,k): return json.loads(c.execute('SELECT v FROM state WHERE k=?',(k,)).fetchone()[0])
def put(c,k,v): c.execute('UPDATE state SET v=? WHERE k=?',(json.dumps(v),k))
def profile(c,uid):
 r=c.execute('SELECT data FROM profiles WHERE uid=?',(uid,)).fetchone();return json.loads(r[0]) if r else {'petStatus':'','pets':[]}
def setprofile(c,uid,v): c.execute('INSERT OR REPLACE INTO profiles VALUES(?,?)',(uid,json.dumps(v)))
def room_access(c,uid,rid):
 return bool(uid and (uid=='owner' or c.execute('SELECT 1 FROM memberships WHERE uid=? AND room=?',(uid,rid)).fetchone()))
def room_list(c,uid):
 return [dict(r) for r in c.execute('SELECT rooms.*, memberships.muted, CASE WHEN memberships.uid IS NULL THEN 0 ELSE 1 END AS joined FROM rooms LEFT JOIN memberships ON rooms.id=memberships.room AND memberships.uid=? WHERE rooms.private=0 OR memberships.uid IS NOT NULL OR ?="owner"',(uid,uid))]
def archive(c,k,item,reason):
 b=load(c,'bin'); b.insert(0,dict(id=secrets.token_hex(12),kind=k,item=item,reason=reason,deleted=stamp())); put(c,'bin',b)
def expire(c):
 posts=load(c,'posts'); keep=[]
 for p in posts:
  if p.get('type')=='Lost' and not p.get('createdAt'): p['createdAt']=time.time(); put(c,'posts',posts)
  if p.get('foundAt') and time.time()>=p['foundAt']+10800: archive(c,'posts',p,'Found for 3 hours')
  elif p.get('type')=='Lost' and time.time()>=p.get('createdAt',time.time())+30*86400: archive(c,'posts',p,'Lost report expired after 30 days')
  else: keep.append(p)
 if len(keep)!=len(posts): put(c,'posts',keep)
def coordinates(d):
 lat=d.get('lat','');lng=d.get('lng','')
 if lat in ('',None) and lng in ('',None):return {}
 lat=float(lat);lng=float(lng);assert -90<=lat<=90 and -180<=lng<=180
 return {'lat':round(lat,5),'lng':round(lng,5)}
def sweep():
 while True:
  try:
   with db() as c: c.execute('BEGIN IMMEDIATE'); expire(c)
  except Exception as e: print('Expiry check:',e,flush=True)
  time.sleep(30)
threading.Thread(target=sweep,daemon=True).start()
class H(BaseHTTPRequestHandler):
 def reply(self,obj,status=200,cookie=None):
  b=json.dumps(obj).encode(); self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');
  if cookie is not None:self.send_header('Set-Cookie','paw_session='+cookie+'; Path=/; HttpOnly; SameSite=Strict; Max-Age='+('604800' if cookie else '0')+('; Secure' if SECURE else ''))
  self.end_headers();self.wfile.write(b)
 def token(self):
  try: return SimpleCookie(self.headers.get('Cookie',''))['paw_session'].value
  except: return ''
 def uid(self,c):
  r=c.execute('SELECT uid FROM sessions WHERE token=? AND expiry>?',(hashlib.sha256(self.token().encode()).hexdigest(),int(time.time()))).fetchone();return r['uid'] if r and (r['uid']=='owner' or c.execute('SELECT 1 FROM users WHERE id=?',(r['uid'],)).fetchone()) else ''
 def state(self,c,uid):
  expire(c)
  u=c.execute('SELECT id,email,name,city,joined,premium FROM users WHERE id=?',(uid,)).fetchone();owner=uid=='owner';posts=json.loads(c.execute("SELECT v FROM state WHERE k='posts'").fetchone()[0]);chat=json.loads(c.execute("SELECT v FROM state WHERE k='chat'").fetchone()[0]);
  for p in posts:p['likes']=[uid] * int(uid in p['likes']) + ['other']*(len(p['likes'])-int(uid in p['likes']))
  return {'places':load(c,'places'),'checkout':{k:v for k in ('PREMIUM','FOREST','SAND','MIDNIGHT','ROSE') if (v:=os.getenv('PAW_CHECKOUT_'+k,'' )).startswith('https://buy.stripe.com/')},'session':uid,'user':dict(u) if u else None,'owner':owner,'posts':posts,'chat':[m for m in chat if room_access(c,uid,m.get('room','general'))], 'profile':profile(c,uid) if uid else {}, 'rooms':room_list(c,uid),'users':[dict(r,pets=[{k:p.get(k,'') for k in ('id','name','species','photo')} for p in profile(c,r['id'])['pets']]) for r in c.execute('SELECT id,email,name,city,joined,premium FROM users')] if owner else [],'bin':load(c,'bin') if owner else [],'logs':[dict(r) for r in c.execute('SELECT * FROM logs ORDER BY rowid DESC LIMIT 100')] if owner else []}
 def do_GET(self):
  if self.path=='/api/state':
   with db() as c:
    c.execute('BEGIN IMMEDIATE');self.reply(self.state(c,self.uid(c)))
  elif re.fullmatch(r'/media/[0-9a-f]{32}',self.path):
   with db() as c:
    c.execute('BEGIN IMMEDIATE');expire(c); uid=self.uid(c); visible=any(x.get('photo')==self.path for x in load(c,'posts')) or any(x.get('photo')==self.path and room_access(c,uid,x.get('room','general')) for x in load(c,'chat')) or (bool(uid) and any(x.get('photo')==self.path for x in profile(c,uid)['pets'])); row=c.execute('SELECT mime,data FROM photos WHERE id=?',(self.path[7:],)).fetchone() if visible or (uid=='owner' and (any(b['item'].get('photo')==self.path for b in load(c,'bin')) or any(p.get('photo')==self.path for r in c.execute('SELECT id FROM users') for p in profile(c,r['id'])['pets']))) else None
   if not row:return self.reply({'error':'Not found'},404)
   self.send_response(200);self.send_header('Content-Type',row[0]);self.send_header('Content-Length',str(len(row[1])));self.send_header('X-Content-Type-Options','nosniff');self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(row[1])
  elif self.path=='/':
   self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('X-Frame-Options','DENY');self.end_headers();self.wfile.write((ROOT/'index.html').read_bytes())
  else:self.reply({'error':'Not found'},404)
 def do_POST(self):
  try:
   if self.headers.get('Origin') not in (None,('https' if SECURE else 'http')+'://'+self.headers.get('Host','')):return self.reply({'error':'Invalid origin'},403)
   if self.headers.get('Content-Type','').split(';')[0]!='application/json':return self.reply({'error':'JSON required'},415)
   n=int(self.headers.get('Content-Length','0')); assert 0<n<15*1024*1024;d=json.loads(self.rfile.read(n));a=self.path.removeprefix('/api/');
   with db() as c:
    c.execute('BEGIN IMMEDIATE');expire(c);uid=self.uid(c);cookie=None
    def log(action):
     row=c.execute('SELECT email FROM users WHERE id=?',(uid,)).fetchone();c.execute('INSERT INTO logs VALUES(?,?,?)',('Owner' if uid=='owner' else row[0] if row else 'Guest',action,stamp()))
    if a in ('login','register','owner'):
     now=int(time.time());ip=self.client_address[0];c.execute('DELETE FROM attempts WHERE t<?',(now-900,));count=c.execute('SELECT count(*) FROM attempts WHERE ip=?',(ip,)).fetchone()[0]
     if count>=10:return self.reply({'error':'Too many attempts. Try again in 15 minutes.'},429)
     c.execute('INSERT INTO attempts VALUES(?,?)',(ip,now));p=str(d.get('password',''));email=str(d.get('email','')).strip().lower();assert len(p)<=256
     if a=='owner':
      if not hmac.compare_digest(p.encode(),OWNER.encode()):return self.reply({'error':'Incorrect credentials'},401)
      uid='owner'
     elif a=='register':
      name=str(d.get('name','')).strip();city=str(d.get('city','')).strip();assert re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email) and len(email)<=254 and 1<=len(name)<=60 and len(city)<=100 and len(p)>=12 and d.get('consent')
      uid=secrets.token_hex(16);salt=secrets.token_hex(16);status=d.get('petStatus','');assert status in ('yes','no','want','');setprofile(c,uid,{'petStatus':status,'pets':[]})
      try:c.execute('INSERT INTO users VALUES(?,?,?,?,?,?,?,0)',(uid,email,name,city,salt,hashpw(p,salt),stamp()))
      except sqlite3.IntegrityError:return self.reply({'error':'Account already exists'},409)
     else:
      u=c.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone();salt=u['salt'] if u else '0'*32;calculated=hashpw(p,salt)
      if not u or not hmac.compare_digest(calculated,u['pw']):return self.reply({'error':'Incorrect credentials'},401)
      uid=u['id']
     c.execute('DELETE FROM sessions WHERE token=?',(hashlib.sha256(self.token().encode()).hexdigest(),));cookie=secrets.token_urlsafe(32);c.execute('INSERT INTO sessions VALUES(?,?,?)',(hashlib.sha256(cookie.encode()).hexdigest(),uid,now+604800));log(a)
    elif a=='logout':
     log('Logged out');c.execute('DELETE FROM sessions WHERE token=?',(hashlib.sha256(self.token().encode()).hexdigest(),));uid='';cookie=''
    elif a=='view':
     if d.get('page') in ['home','map','chat','premium','owner','lost','adopt','profile','notifications']:log('Viewed '+d['page'])
    else:
     if not uid:return self.reply({'error':'Sign in first'},401)
     if a in ('remove','deleteChat','deleteComment','deleteUser','purge','restore','setPremium','deletePlace','verifyPlace') and uid!='owner':return self.reply({'error':'Owner access required'},403)
     k='chat' if a in ('chat','deleteChat') else 'posts';items=json.loads(c.execute('SELECT v FROM state WHERE k=?',(k,)).fetchone()[0]);u=c.execute('SELECT name FROM users WHERE id=?',(uid,)).fetchone();name='Paw Peak · Owner' if uid=='owner' else u[0]
     if a=='savePlace':
      kind=str(d.get('kind',''));assert kind in ('vet','park','event','friendly','danger')
      if kind!='danger' and uid!='owner':return self.reply({'error':'Owner access required'},403)
      entry={key:str(d.get(key,'')).strip()[:limit] for key,limit in [('title',100),('location',200),('description',2000),('date',40),('contact',200)]}
      assert entry['title'] and entry['location'] and entry['description']
      entry.update(coordinates(d));entry.update(id=secrets.token_hex(12),kind=kind,verified=False,createdAt=time.time())
      if kind=='event':assert datetime.fromisoformat(entry['date'])
      places=load(c,'places');places.insert(0,entry);put(c,'places',places)
     elif a in ('deletePlace','verifyPlace'):
      places=load(c,'places');entry=next((x for x in places if x['id']==d.get('id')),None);assert entry
      if a=='deletePlace':archive(c,'places',entry,'Removed by owner');places.remove(entry)
      else:entry['verified']=True
      put(c,'places',places)
     elif a=='setPremium':
      target=str(d.get('id',''));assert isinstance(d.get('enabled'),bool) and c.execute('SELECT 1 FROM users WHERE id=?',(target,)).fetchone();c.execute('UPDATE users SET premium=? WHERE id=?',(int(d['enabled']),target))
     elif a=='appearance':
      v=profile(c,uid);assert d.get('colour') in ('forest','navy','plum','charcoal') and d.get('font') in ('system','serif','rounded');v['appearance']={'colour':d['colour'],'font':d['font']};setprofile(c,uid,v)
     elif a=='notifications':
      v=profile(c,uid);v['notifications']={key:bool(d.get(key)) for key in ('lost','adopt','chat','care','community')};setprofile(c,uid,v)
     elif a=='petStatus':
      v=profile(c,uid);assert d.get('status') in ('yes','no','want');v['petStatus']=d['status'];setprofile(c,uid,v)
     elif a in ('saveCare','completeCare','deleteCare'):
      if uid!='owner' and not c.execute('SELECT premium FROM users WHERE id=?',(uid,)).fetchone()[0]:return self.reply({'error':'Premium required'},403)
      v=profile(c,uid);tasks=v.setdefault('care',[]);tid=str(d.get('id',''));task=next((x for x in tasks if x['id']==tid),None)
      if a=='saveCare':
       pid=str(d.get('pet',''));assert any(x['id']==pid for x in v['pets']);title=str(d.get('title','')).strip();assert 0<len(title)<=120 and len(tasks)<500
       due=datetime.fromisoformat(str(d.get('due','')));assert due.tzinfo is None
       category=d.get('category');assert category in ('Vet','Medication','Vaccination','Feeding','Exercise','Grooming','Parasite prevention','Other')
       repeat=int(d.get('repeat',0));assert repeat in (0,1,7,30)
       tasks.append(dict(id=secrets.token_hex(12),pet=pid,title=title,due=due.isoformat(timespec='minutes'),category=category,repeat=repeat,done=False,notes=str(d.get('notes',''))[:1000]))
      elif a=='deleteCare':
       assert task;tasks.remove(task)
      else:
       assert task and not task['done'];task['done']=True;task['completedAt']=stamp()
       if task['repeat']:
        assert len(tasks)<500;tasks.append(dict(task,id=secrets.token_hex(12),due=(datetime.fromisoformat(task['due'])+timedelta(days=task['repeat'])).isoformat(timespec='minutes'),done=False,completedAt=''))
      setprofile(c,uid,v)
     elif a in ('savePet','deletePet'):
      v=profile(c,uid);pets=v['pets'];pid=str(d.get('id',''));old=next((x for x in pets if x['id']==pid),None);entitled=uid=='owner' or bool(c.execute('SELECT premium FROM users WHERE id=?',(uid,)).fetchone()[0]);
      if a=='deletePet':
       assert old;v['pets']=[x for x in pets if x['id']!=pid];v['care']=[x for x in v.get('care',[]) if x['pet']!=pid]
      else:
       assert old or len(pets)<(20 if entitled else 1);namepet=str(d.get('name','')).strip();assert 0<len(namepet)<=80
       pet={'id':pid if old else secrets.token_hex(12),'name':namepet,'species':str(d.get('species',''))[:60],'photo':save_photo(c,d.get('photo','')) if d.get('photo') else (old or {}).get('photo','')}
       for field in ('vet','appointment','history'):
        pet[field]=str(d.get(field,''))[:5000] if entitled else (old or {}).get(field,'')
       if pet['appointment']: datetime.fromisoformat(pet['appointment'])
       v['pets']=[x for x in pets if x['id']!=pid]+[pet]
      setprofile(c,uid,v)
     elif a=='createRoom':
      title=str(d.get('name','')).strip();assert 1<=len(title)<=60;rid=secrets.token_hex(16);c.execute('INSERT INTO rooms VALUES(?,?,?,1)',(rid,title,uid));c.execute('INSERT INTO memberships VALUES(?,?,0)',(uid,rid))
     elif a in ('joinRoom','leaveRoom','muteRoom'):
      rid=str(d.get('room',''));assert c.execute('SELECT 1 FROM rooms WHERE id=?',(rid,)).fetchone()
      if a=='joinRoom':c.execute('INSERT OR IGNORE INTO memberships VALUES(?,?,0)',(uid,rid))
      elif a=='leaveRoom':c.execute('DELETE FROM memberships WHERE uid=? AND room=?',(uid,rid))
      else:c.execute('UPDATE memberships SET muted=? WHERE uid=? AND room=?',(int(bool(d.get('muted'))),uid,rid))
     elif a=='publish':
      assert d.get('type') in ['Lost','Found','Adopt me','Sale','Community'];item={k:str(d.get(k,'')) for k in ['type','title','location','description','photo']};assert 0<len(item['title'])<=100 and 0<len(item['location'])<=200 and 0<len(item['description'])<=3000;item.update({k:str(d.get(k,''))[:200] for k in ('species','age','breed','sex','seen','contact','temperament','fee')});item.update(coordinates(d));item['photo']=save_photo(c,item['photo']);items.insert(0,dict(item,id=secrets.token_hex(12),author=name,authorId=uid,createdAt=time.time(),likes=[],comments=[]))
     elif a=='chat':
      rid=str(d.get('room','general'));assert c.execute('SELECT 1 FROM rooms WHERE id=?',(rid,)).fetchone() and room_access(c,uid,rid);msg=str(d.get('message','')).strip();photo=save_photo(c,str(d.get('photo','')));assert len(msg)<=1000 and (msg or photo);items.append(dict(id=secrets.token_hex(12),name=name,authorId=uid,text=msg,time=stamp(),photo=photo,room=rid))
     elif a in ['remove','deleteChat']:
      item=next((x for x in items if x['id']==d.get('id')),None);assert item is not None
      archive(c,k,item,'Removed by owner');items=[x for x in items if x['id']!=d.get('id')]
     elif a=='markFound':
      item=next((x for x in items if x['id']==d.get('id')),None);assert item and item['type']=='Lost' and not item.get('foundAt')
      if uid!='owner' and item.get('authorId')!=uid:return self.reply({'error':'Only the author or owner can mark this pet found'},403)
      item['foundAt']=time.time()
     elif a=='deleteComment':
      item=next((x for x in items if x['id']==d.get('id')),None);assert item is not None
      i=d.get('index');assert isinstance(i,int) and 0<=i<len(item['comments']);archive(c,'comment',dict(postId=item['id'],comment=item['comments'].pop(i)),'Removed by owner')
     elif a=='deleteUser':
      target=str(d.get('id',''));assert target!='owner';row=c.execute('SELECT id,email,name,city,joined,premium FROM users WHERE id=?',(target,)).fetchone();assert row
      archive(c,'account',dict(row),'Account deleted by owner');c.execute('DELETE FROM sessions WHERE uid=?',(target,));c.execute('DELETE FROM users WHERE id=?',(target,));c.execute('DELETE FROM profiles WHERE uid=?',(target,));c.execute('DELETE FROM memberships WHERE uid=?',(target,))
     elif a in ('purge','restore'):
      b=load(c,'bin'); entry=next((x for x in b if x['id']==d.get('id')),None);assert entry
      obj=entry['item'];kind=entry['kind']
      if a=='restore':
       if kind=='account':return self.reply({'error':'Deleted accounts cannot be restored'},400)
       if kind in ('posts','chat'):
        obj.pop('foundAt',None);obj['createdAt']=time.time();dest=items if kind==k else load(c,kind);dest.append(obj)
        if kind!=k:put(c,kind,dest)
       elif kind=='places':
        places=load(c,'places');places.append(obj);put(c,'places',places)
       elif kind=='comment':
        parent=next((x for x in items if x['id']==obj['postId']),None);assert parent;parent['comments'].append(obj['comment'])
      elif re.fullmatch(r'/media/[0-9a-f]{32}',obj.get('photo','')):c.execute('DELETE FROM photos WHERE id=?',(obj['photo'][7:],))
      put(c,'bin',[x for x in b if x['id']!=entry['id']])
     elif a in ['like','comment']:
      item=next((x for x in items if x['id']==d.get('id')),None);assert item is not None
      if a=='like':
       if uid in item['likes']:item['likes'].remove(uid)
       else:item['likes'].append(uid)
      else:
       msg=str(d.get('comment','')).strip();assert 0<len(msg)<=500;item['comments'].append(dict(name=name,text=msg))
     elif a=='premium':
      return self.reply({'error':'Premium access is granted by the owner.'},403)
     else:return self.reply({'error':'Unknown action'},404)
     c.execute('UPDATE state SET v=? WHERE k=?',(json.dumps(items),k));log(a)
    result=self.state(c,uid);c.commit();self.reply(result,cookie=cookie)
  except (ValueError,TypeError,AssertionError,KeyError):self.reply({'error':'Invalid input. Check your details.'},400)
if __name__=='__main__':
 print('Paw Peak: http://127.0.0.1:8000',flush=True);ThreadingHTTPServer((os.getenv('PAW_BIND','0.0.0.0' if os.getenv('PORT') else '127.0.0.1'),int(os.getenv('PORT','8000'))),H).serve_forever()
