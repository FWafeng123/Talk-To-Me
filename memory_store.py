import sqlite3
from datetime import datetime,timedelta
from pathlib import Path
class Memory:
 def __init__(self,path):
  Path(path).parent.mkdir(parents=True,exist_ok=True);self.db=sqlite3.connect(path,check_same_thread=False);self.db.row_factory=sqlite3.Row;self._schema()
 def _cols(self,t):return {r['name'] for r in self.db.execute(f'pragma table_info({t})')}
 def _schema(self):
  self.db.execute('create table if not exists turns(id integer primary key,t text,r text,x text)');c=self._cols('turns')
  if 'role' not in c:self.db.execute('alter table turns add column role text')
  if 'text' not in c:self.db.execute('alter table turns add column text text')
  self.db.execute("update turns set role=coalesce(nullif(role,''),r),text=coalesce(nullif(text,''),x)")
  self.db.execute('create table if not exists learn(id integer primary key,day text,term text,lemma text,kind text,meaning text,example text,source text)');c=self._cols('learn')
  for name in ('pronunciation','pos','meaning_zh','display_no'):
   if name not in c:self.db.execute(f"alter table learn add column {name} {'integer' if name=='display_no' else 'text'}")
  self._renumber_learning();self.db.commit()
 def _renumber_learning(self):
  rows=self.db.execute('select id from learn order by id asc').fetchall()
  self.db.executemany('update learn set display_no=? where id=?',[(no,int(row['id'])) for no,row in enumerate(rows,1)])
 def apply_display_numbers(self,items):
  self._renumber_learning()
  by_id={int(r['id']):int(r['display_no']) for r in self.db.execute('select id,display_no from learn')}
  by_lemma={str(r['lemma']).lower():int(r['display_no']) for r in self.db.execute('select lemma,display_no from learn')}
  for item in items or []:
   item_id=item.get('id')
   if item_id is not None and int(item_id) in by_id:item['display_no']=by_id[int(item_id)]
   else:item['display_no']=by_lemma.get(str(item.get('lemma') or item.get('term') or '').lower())
  self.db.commit();return items
 def turn(self,r,x):
  if not(x or '').strip():return
  t=datetime.now().isoformat(timespec='seconds');self.db.execute('insert into turns(t,r,x,role,text) values(?,?,?,?,?)',(t,r,x,r,x));self.db.commit()
 def recent(self,n=30):
  rows=self.db.execute("select coalesce(nullif(role,''),r) role,coalesce(nullif(text,''),x) text from turns order by id desc limit ?",(n,)).fetchall()[::-1];return '\n'.join(f"{r['role']}: {r['text']}" for r in rows if r['text'])
 def context(self):return 'Long-term companion memory. Use naturally; never announce memory.\n'+self.recent(30)
 def learn(self,a):
  day=datetime.now().date().isoformat();lemma=a['lemma'].lower()
  row=self.db.execute('select id from learn where lemma=? order by id desc limit 1',(lemma,)).fetchone()
  values=(day,a['term'],lemma,a['kind'],a.get('pronunciation',''),a.get('pos',''),a['meaning'],a.get('meaning_zh',''),a['example'],a['source'])
  if row:
   item_id=int(row['id']);self.db.execute('update learn set day=?,term=?,lemma=?,kind=?,pronunciation=?,pos=?,meaning=?,meaning_zh=?,example=?,source=? where id=?',values+(item_id,))
  else:
   cur=self.db.execute('insert into learn(day,term,lemma,kind,pronunciation,pos,meaning,meaning_zh,example,source) values(?,?,?,?,?,?,?,?,?,?)',values);item_id=int(cur.lastrowid)
  self._renumber_learning();row=self.db.execute('select display_no from learn where id=?',(item_id,)).fetchone();self.db.commit();a['id']=item_id;a['display_no']=int(row['display_no']) if row else None;return item_id
 def delete_learning_term(self,term):
  term=(term or '').strip().lower();row=self.db.execute('select id,term from learn where lower(lemma)=? or lower(term)=? order by id desc limit 1',(term,term)).fetchone()
  if not row:return {'ok':False,'error':'Learning item not found.'}
  self.db.execute('delete from learn where id=?',(int(row['id']),));self._renumber_learning();self.db.commit();return {'ok':True,'id':int(row['id']),'term':row['term']}
 def delete_learning_item(self,item_id):
  try:item_id=int(item_id)
  except (TypeError,ValueError):return {'ok':False,'error':'Invalid learning item.'}
  row=self.db.execute('select term from learn where id=?',(item_id,)).fetchone()
  if not row:return {'ok':False,'error':'Learning item not found.'}
  self.db.execute('delete from learn where id=?',(item_id,));self._renumber_learning();self.db.commit();return {'ok':True,'term':row['term']}
 def review(self):
  cutoff=(datetime.now()-timedelta(days=9)).date().isoformat();self.db.execute('delete from learn where day<?',(cutoff,));self._renumber_learning();self.db.commit();return [dict(x) for x in self.db.execute('select * from learn order by CAST(display_no AS INTEGER) desc,id desc')]
