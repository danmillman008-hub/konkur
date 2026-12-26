"""Local handoff journal. Standard library only. Read AGENTS.md before editing."""
from pathlib import Path
import os,sys,hashlib,json,zipfile,datetime,sqlite3
root=Path(__file__).resolve().parent
os.chdir(root)
def require(test,msg):
 if not test:raise ValueError(msg)
def dump(v):return json.dumps(v,ensure_ascii=False,indent=2,sort_keys=True)+'\n'
def load(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def write(p,text):
 p=Path(p);tmp=p.with_suffix('.tmp');tmp.write_bytes(text.encode());tmp.replace(p)
def safe(p,updates=False):
 path=Path(p)
 require(not path.is_absolute() and '..' not in path.parts and root in path.resolve().parents and path.is_file() and not path.is_symlink(),'Bad path '+p)
 if updates:require(path.parts[0]=='updates','Only updates/ for new files')
 return path
def valid(e,s,rev,head):
 require(e['base']==head and e['rev']==rev,'Stale branch or broken chain')
 for k in ('agent','done','why','uncertain','feedback','next','verified'):
  require(isinstance(e[k],str) and e[k].strip() and e[k]!='...','Complete '+k)
 require(isinstance(e['evidence'],list) and e['evidence'] and all(isinstance(a,str) and a.strip() and a!='...' for a in e['evidence']),'Missing evidence')
 require(type(e['set'])==dict and (not s or set(e['set'])<=set(s)),'Unknown state field')
 for k,v in e['set'].items():
  if k=='priorities':require(type(v)==list and len(v)>0 and all(isinstance(a,str) and a.strip() for a in v),'Missing priorities')
  else:require(type(v)==str and v.strip(),'Empty change')
 s.update(e['set']);s['next']=e['next']
def replay():
 s={};files={};head='genesis';events=sorted(Path('log').glob('*.json'))
 require(events,'Empty history')
 for rev,p in enumerate(events,1):
  require(p.name==f'{rev:05}.json','History gap')
  e=load(p);valid(e,s,rev,head)
  for k,h in e['files'].items():
   require(k not in files and digest(safe(k,rev>1))==h,'Changed file '+k)
   files[k]=h
  head=digest(p)
 return s,files,head,rev,e
def views(s,h,r,e):
 brief=f"""# حافظهٔ کنکور | نسخهٔ {r}
**هدف**　{s['goal']}

**وضعیت**　{s['status']}

**اگر گفت ادامه بده**　{s['next']}

**اگر خواست تدریس کنی**　{s['resume']}

**اولویت‌ها از بالاتر به پایین**　
"""+'\n'.join(str(i)+'. '+a for i,a in enumerate(s['priorities'],1))+f"""

**سبک**　{s['style']}

**حدود اطمینان**　{s['limits']}

**آخرین کار**　{e['done']}

**ابهام آخرین نوبت**　{e['uncertain']}

**ورودی کار**　{s['data']}

برای روش به‌روزرسانی AGENTS.md را بخوان. قبل از شروع تدریس TEACHING.md و فقط شواهد همان بخش را ببین. تاریخچه در HISTORY.md و log، نقشهٔ منابع در SOURCES.md و تصمیم‌های پژوهشی در RESEARCH.md است. این فایل به‌تنهایی جای بانک را نمی‌گیرد.

شناسهٔ نسخه　{h[:16]}
"""
 return {'START.md':brief,'STATE.json':dump({'revision':r,'head':h,'state':s,'latest':e})}
def check(out):
 for k,v in out.items():require(Path(k).is_file() and Path(k).read_bytes()==v.encode(),'Generated file stale: '+k+' . Inspect log then run rebuild')
 db=sqlite3.connect('file:data/Griffith.db?mode=ro&immutable=1',uri=True)
 require(db.execute('pragma quick_check').fetchone()[0]=='ok','Database error')
 n=db.execute('select count(*) from pairs').fetchone()[0]
 j=db.execute("select count(*) from (select code from lesson_review union select code from alternatives where review!='')").fetchone()[0]
 require((n,j)==(556,11),'Unexpected baseline snapshot')
 db.close()
def main(cmd):
 s,files,h,r,e=replay();out=views(s,h,r,e)
 if cmd=='rebuild':
  for p,v in out.items():write(p,v)
  return
 check(out)
 if cmd=='check':print('OK',r,h[:16],len(files),'files')
 elif cmd=='status':print(out['START.md'])
 elif cmd=='draft':
  a={k:'...' for k in ['agent','done','why','uncertain','feedback','verified','next']}
  a.update(base=h,rev=r+1,evidence=['...'],files=[],set={})
  Path('updates').mkdir(exist_ok=True)
  with open('next.json','x',encoding='utf-8') as f:f.write(dump(a))
 elif cmd=='save':
  a=load('next.json');valid(a,s,r+1,h)
  require(isinstance(a['files'],list) and all(k not in files for k in a['files']),'Use fresh paths')
  a['files']={k:digest(safe(k,True)) for k in a['files']}
  a['utc']=datetime.datetime.now(datetime.timezone.utc).isoformat()
  p=Path('log')/f'{r+1:05}.json'
  tmp=Path('pending.tmp');tmp.write_bytes(dump(a).encode())
  with open(p,'xb') as f:f.write(tmp.read_bytes())
  tmp.unlink();main('rebuild');main('check');Path('next.json').unlink()
 elif cmd=='pack':
  require(not Path('next.json').exists(),'Unsaved draft')
  paths=sorted([*files,*out]+[p.as_posix() for p in Path('log').glob('*.json')])
  dest=root.parent/f'Konkur-Memory-v{r:03}-{h[:8]}.zip'
  with zipfile.ZipFile(dest,'x',8) as z:
   for p in paths:z.write(safe(p),p)
  with zipfile.ZipFile(dest) as z:require(z.testzip() is None,'Bad zip')
  print(dest.name)
 else:raise ValueError('check | status | draft | save | rebuild | pack')
if __name__=='__main__':main(sys.argv[1] if len(sys.argv)>1 else 'check')
