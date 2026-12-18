import json,os,re,threading,time,urllib.request
import llm_client

G={'premium':('of especially high quality, value, or status, and therefore often more expensive than standard alternatives','The AITO M9 is positioned as a premium electric SUV, combining advanced driver-assistance technology, a refined cabin, and extensive comfort features for long journeys.'),'luxuries':('expensive or desirable comforts that are enjoyable but not essential for ordinary daily life','The cabin includes several modern luxuries, such as massaging seats, adjustable ambient lighting, and a high-quality sound system designed to make long trips more relaxing.'),
'gigafactory':('a very large factory designed for high-volume production, especially of batteries, electric vehicles, or other advanced technology','A modern gigafactory can integrate battery-cell production, pack assembly, quality control, and logistics within one highly automated industrial site.'),
'incredibly':('to an unusually great degree; used to strongly intensify an adjective or adverb','The new simulation platform is incredibly useful because it lets engineers compare several design options before building an expensive physical prototype.'),
'reusable':('designed so that it can be used again instead of being discarded after one use','Reusable launch vehicles can lower long-term mission costs when the same hardware is recovered, inspected, and flown safely many times.'),
'battery swapping':('replacing a depleted electric-vehicle battery with a fully charged battery instead of waiting for it to recharge','Battery swapping can reduce vehicle downtime for high-mileage fleets, provided that manufacturers agree on compatible packs and reliable safety standards.'),
'mainstream':('widely accepted, used, or understood by most people rather than limited to a small specialist group','Electric vehicles became mainstream only after charging networks expanded, prices fell, and ordinary drivers gained confidence in daily usability.'),
'transport':('the movement of people or goods from one place to another, or the systems used for that movement','Future transport systems will need to combine cleaner energy, efficient infrastructure, and reliable digital services to support growing cities.'),
'vehicle':('a machine used for carrying people or goods, especially on land','The vehicle was redesigned with a lighter body structure so that efficiency improved without compromising crash performance or passenger safety.'),
'vehicles':('machines used for carrying people or goods, especially on land','Connected vehicles can exchange real-time information with roads and nearby traffic, helping drivers anticipate hazards before they become emergencies.'),
'launch':('to send a rocket, spacecraft, product, or project into operation','The company plans to launch the new platform after engineers complete durability testing and verify that the manufacturing process is stable.'),
'sophisticated':('advanced, complex, and carefully developed','The plant uses a sophisticated quality-control system that combines camera inspection, process data, and statistical analysis to detect subtle defects.'),
'ubiquitous':('present, found, or used almost everywhere','Smartphones have become ubiquitous because they combine communication, navigation, payment, entertainment, and work tools in one portable device.'),
'ephemeral':('lasting for only a short time','Some technology trends are ephemeral, while others gradually reshape products, customer expectations, and entire industrial supply chains.'),
'quintessential':('representing the most typical or perfect example of a particular quality','The compact electric hatchback is the quintessential city vehicle: efficient, easy to park, and practical for short daily journeys.'),
'perspicacious':('showing a sharp ability to notice and understand difficult or subtle things','A perspicacious engineer may recognize an emerging failure pattern long before the available test data makes the problem obvious to everyone else.'),
'mellifluous':('pleasantly smooth and musical to hear','The presenter had a mellifluous voice, which made a highly technical explanation sound calm, clear, and unexpectedly engaging.'),
'conundrum':('a difficult and confusing problem that has no obvious solution','The team faced a conundrum: reducing vehicle mass would improve efficiency, but the new design still had to meet demanding crash requirements.'),
'serendipity':('the chance discovery of something useful or valuable while looking for something else','Through serendipity, an unexpected test result led the researchers to a coating that performed better than the material they originally intended to study.'),
'paradigm':('a model, pattern, or way of thinking that shapes how a subject is understood','Software-defined vehicles represent a new engineering paradigm in which features can continue to evolve after the car has left the factory.'),
'malleable':('able to be shaped easily without breaking, or easily influenced','Aluminum becomes more malleable at elevated temperatures, allowing complex panels to be formed with lower forces and fewer surface defects.'),
'resilient':('able to recover quickly after difficulty, damage, or deformation','A resilient supply chain can continue serving customers even when one supplier, shipping route, or production site is unexpectedly disrupted.'),
'intricate':('containing many small, detailed, and interconnected parts','The battery enclosure has an intricate internal structure that must manage loads, cooling channels, electrical isolation, and manufacturability at the same time.'),
'intellectual property':('legal rights that protect inventions, designs, creative work, and confidential technical knowledge','Before sharing the new process with external partners, the company reviewed its intellectual property strategy and clarified which technical details could be disclosed.'),
'thermal conductivity':('the ability of a material to transfer heat through itself','High thermal conductivity helps aluminum spread heat away from battery cells, although the complete cooling system still requires careful interface design.'),
'tensile strength':('the maximum pulling stress a material can withstand before breaking','The alloy provides high tensile strength, but engineers must also consider ductility and fatigue performance under realistic service conditions.'),
'fatigue resistance':('the ability of a material or component to withstand repeated loading without cracking','Good fatigue resistance is essential for suspension parts because the components experience millions of changing loads throughout the vehicle’s life.'),
'corrosion resistance':('the ability of a material to resist deterioration caused by chemical or environmental exposure','The coating improves corrosion resistance in winter conditions, where moisture and road salt can aggressively attack unprotected metal surfaces.'),
'formability':('the ability of a material to be shaped into a component without cracking, wrinkling, or failing','The sheet offers enough formability for complex automotive panels while still providing the strength needed in the finished structure.'),
'ductility':('the ability of a material to deform permanently without breaking','Adequate ductility allows a crash structure to absorb energy through controlled deformation instead of failing suddenly in a brittle manner.'),
'body-in-white':('the welded vehicle body structure before painting, trim, and major systems are installed','Engineers reduced the body-in-white mass by combining tailored blanks, optimized joints, and high-strength materials in the main load paths.'),
'hot stamping':('a forming process in which heated sheet material is shaped in a press','Hot stamping can form complex high-strength parts, but temperature control and tool design are critical for consistent mechanical properties.'),
'giga casting':('large-scale high-pressure die casting used to produce major vehicle structural sections as single pieces','Giga casting can replace many stamped and welded components, although repairability, investment cost, and process control remain important considerations.'),
'molten metal':('metal heated until it becomes liquid','The molten metal must fill the die quickly and evenly before solidification begins, otherwise porosity or incomplete filling may occur.'),
'manufacturing process':('a planned sequence of operations used to transform materials into a finished product','A stable manufacturing process should deliver consistent quality across shifts, machines, operators, and normal variations in incoming material.'),
'rule out':('to decide that something is not possible after considering the available evidence','The investigation could not rule out a software fault until engineers compared event logs with physical evidence from the damaged components.'),
'account for':('to explain or include a particular factor when making a calculation or judgment','The simulation must account for temperature, strain rate, and material variation if it is expected to predict real crash behavior accurately.'),
}

ALIASES={
 'gigafactory':['gigafactory','gigafactories','giga-factory','giga-factories','giga factory','giga factories'],
}
def _shorten_card(meaning,example):
 words=meaning.split();meaning=' '.join(words[:12])
 if meaning and meaning[-1] not in '.!?':meaning=meaning.rstrip(',;:')
 words=example.split();example=' '.join(words[:20])
 if example and example[-1] not in '.!?':example=example.rstrip(',;:')+'.'
 return meaning,example

class LiveWordScanner:
 def __init__(self,m,e,max_rows=20):
  self.m=m;self.e=e;self.rows=[];self.seen=set();self.max=max_rows;self.last_coco='';self.last_candidate='';self.pending_manual_candidate=''
  # Repair legacy learning cards whose IPA/POS fields are empty, without blocking app startup.
  threading.Thread(target=self._backfill_missing_pronunciations,daemon=True).start()
 def _publish(self):
  self.rows=self.rows[-self.max:]
  try:self.m.apply_display_numbers(self.rows)
  except Exception as ex:print('[live_words] display numbering sync failed:',repr(ex))
  self.e('words_full',list(self.rows))
 def _match(self,canonical,text):
  forms=ALIASES.get(canonical,[canonical])
  for form in forms:
   m=re.search(r'(?<![a-z])'+re.escape(form)+r'(?![a-z])',text,re.I)
   if m:return m
  return None
 def scan(self,role,text):
  if role=='coco':
   self.last_coco=text or self.last_coco
   # Prefer explicitly quoted/capitalized lexical mentions for later pronouns such as 'add it'.
   quoted=re.findall(r'["“]([A-Za-z][A-Za-z -]{2,40})["”]',text or '')
   if quoted:
    self.pending_manual_candidate=quoted[-1].strip().lower()
  low=(text or '').lower();added=[]
  for canonical,(meaning,example) in sorted(G.items(),key=lambda x:-len(x[0])):
   match=self._match(canonical,low)
   if not match:continue
   self.last_candidate=canonical
   if role=='coco':self.pending_manual_candidate=canonical
   if canonical in self.seen:continue
   meaning,example=_shorten_card(meaning,example)
   self.seen.add(canonical);item={'term':canonical,'lemma':canonical,'kind':'expression' if ' ' in canonical else 'word','pronunciation':'','pos':'','meaning':meaning,'meaning_zh':'','example':example,'source':role};self.m.learn(item);self.rows.append(item);added.append(item)
   if len(added)>=3:break
  if added:self._publish()
 def _context(self):
  c=self.last_coco or ''
  try:c+=' '+self.m.recent(12)
  except:pass
  return c.lower()
 def _resolve(self,term):
  term=term.lower().strip(' .!?"“”');context=self._context()
  for canonical,forms in ALIASES.items():
   if term in forms or any(re.search(r'(?<![a-z])'+re.escape(form)+r'(?![a-z])',context) for form in forms if term==canonical):return canonical
  if re.search(r'(?<![a-z])'+re.escape(term)+r'(?![a-z])',context):return term
  variants={term,term.rstrip('s'),term+'s'}
  if term.endswith('ies'):variants.add(term[:-3]+'y')
  if term.endswith('ed'):variants|={term[:-2],term[:-1]}
  if term.endswith('ing'):variants|={term[:-3],term[:-3]+'e'}
  for variant in variants:
   if variant and re.search(r'(?<![a-z])'+re.escape(variant)+r'(?![a-z])',context):return variant
  return ''
 def _json_object(self,text):
  text=str(text or '').strip()
  text=re.sub(r'^```(?:json)?\s*|\s*```$','',text,flags=re.I)
  start=text.find('{');end=text.rfind('}')
  if start>=0 and end>start:text=text[start:end+1]
  return json.loads(text)
 def _request_card(self,item,context):
  if not llm_client.provider():return None
  prompt=f"""Create a compact English-learning dictionary card for "{item['term']}". Recent context:\n{context[-1800:]}\nReturn one JSON object only with these exact keys: pronunciation, pos, meaning, meaning_zh, example. pronunciation MUST be IPA wrapped in forward slashes, including for multi-word expressions. pos must be a concise part of speech or expression type. meaning must be a concise learner-friendly English definition. meaning_zh must be concise Simplified Chinese. example must be one natural sentence. Never leave pronunciation or pos empty."""
  messages=[{'role':'system','content':'You are an accurate English lexicographer. IPA is mandatory. Output valid JSON only.'},{'role':'user','content':prompt}]
  return llm_client.json_chat(messages,max_tokens=160,timeout=22)
 def _backfill_missing_pronunciations(self):
  time.sleep(1.2)
  if not llm_client.provider():return
  try:items=[dict(x) for x in self.m.review() if not str(x.get('pronunciation') or '').strip() or not str(x.get('pos') or '').strip()]
  except Exception as ex:
   print('[live_words] IPA backfill load failed:',repr(ex));return
  repaired=0
  for item in items:
   try:
    result=self._request_card(item,'Existing saved Live Words / Expressions item.')
    if not result:continue
    ipa=str(result.get('pronunciation') or '').strip();pos=str(result.get('pos') or '').strip()
    if not ipa or not pos:continue
    if not (ipa.startswith('/') and ipa.endswith('/')):ipa='/'+ipa.strip('/')+'/'
    item['pronunciation']=ipa;item['pos']=pos
    item['meaning']=str(result.get('meaning') or item.get('meaning') or '').strip()
    item['meaning_zh']=str(result.get('meaning_zh') or item.get('meaning_zh') or '').strip()
    item['example']=str(result.get('example') or item.get('example') or '').strip()
    self.m.learn(item);repaired+=1
    time.sleep(.12)
   except Exception as ex:print('[live_words] IPA backfill item failed:',item.get('term'),repr(ex))
  if repaired:
   print(f'[live_words] restored IPA/POS for {repaired} saved items')
   self.e('system',f'Pronunciation restored for {repaired} saved learning items · reopen Review to refresh')
 def _enrich(self,item,context):
  if not os.getenv('DASHSCOPE_API_KEY','').strip():return
  try:
   result=self._request_card(item,context)
   if not result:return
   ipa=str(result.get('pronunciation') or '').strip();pos=str(result.get('pos') or '').strip()
   if ipa and not (ipa.startswith('/') and ipa.endswith('/')):ipa='/'+ipa.strip('/')+'/'
   item['pronunciation']=ipa or item.get('pronunciation','')
   item['pos']=pos or item.get('pos','')
   item['meaning']=str(result.get('meaning') or item.get('meaning') or '').strip()
   item['meaning_zh']=str(result.get('meaning_zh') or item.get('meaning_zh') or '').strip()
   item['example']=str(result.get('example') or item.get('example') or '').strip()
   self.m.learn(item);self._publish()
  except Exception as ex:print('[live_words] enrichment failed:',item.get('term'),repr(ex))
 def manual_from_command(self,text):
  """Manual user request always wins; tolerate common ASR variants of 'Live Words list'."""
  normalized=re.sub(r'\b(?:um+|uh+|erm+|em+)\b',' ',text or '',flags=re.I)
  normalized=re.sub(r'\s+',' ',normalized).strip()
  # ASR commonly returns world words / world world list / nine words / lab words.
  destination=r'(?:the\s+)?(?:(?:live|lab|word|world|nine)\s+){0,3}(?:words?|list)'
  pronoun=bool(re.search(r'(?:please\s+)?(?:add|save|include|put)\s+(?:it|that|that word|that expression)(?:\s+(?:to|into|in)\s+'+destination+r')?',normalized,re.I))
  captured=''
  if pronoun:
   captured=self.pending_manual_candidate or self.last_candidate
  else:
   patterns=[
    r'(?:please\s+)?(?:add|put|save|include)\s+["“]?(.+?)["”]?\s+(?:to|into|in)\s+'+destination,
    r'(?:please\s+)?(?:add|put|save|include)\s+["“]?(.+?)["”]?\s+(?:to|into|in)\s+(?:the\s+)?list',
    r'(?:please\s+)?(?:add|put|save|include)\s+(?:the\s+)?(?:word|phrase|expression)\s+["“]?(.+?)["”]?(?:\s+(?:to|into|in)\s+'+destination+r')?',
   ]
   for pattern in patterns:
    match=re.search(pattern,normalized,re.I)
    if match:captured=match.group(1).strip(' .!?"“”');break
  if not captured:return {'recognized':False,'saved':False,'term':''}
  captured=re.sub(r'^(?:please\s+)?(?:add|put|save|include)\s+','',captured,flags=re.I).strip()
  # Explicit user requests have absolute priority.
  # Explicit manual words are never filtered by automatic Live Words selection.
  term=captured.lower().strip(' .!?"“”')
  for canonical,forms in ALIASES.items():
   if term in forms:term=canonical;break
  if not term:self.e('manual_word_missing',captured or 'that word');return {'recognized':True,'saved':False,'term':captured or 'that word'}
  if term in self.seen:
   existing=next((item for item in self.rows if item.get('lemma')==term),None)
   if existing:
    self.rows=[item for item in self.rows if item.get('lemma')!=term];existing['source']='manual';self.rows.insert(0,existing);self.m.learn(existing)
   self._publish();self.e('manual_word_saved',term);return {'recognized':True,'saved':True,'term':term}
  meaning,example=G.get(term,(f'a useful English word or expression chosen by the user',f'The conversation used “{term}” in a way that is worth remembering and practising in future discussions.'))
  meaning,example=_shorten_card(meaning,example)
  item={'term':term,'lemma':term,'kind':'expression' if ' ' in term else 'word','pronunciation':'','pos':'','meaning':meaning,'meaning_zh':'','example':example,'source':'manual'}
  self.seen.add(term);self.m.learn(item);self.rows.append(item);self._publish();self.e('manual_word_saved',term)
  if term not in G:threading.Thread(target=self._enrich,args=(item,self._context()),daemon=True).start()
  return {'recognized':True,'saved':True,'term':term}
 def add_manual(self,term):
  term=' '.join(str(term or '').strip().split()).lower().strip(' .!?"“”')
  if not term:return {'ok':False,'error':'Enter a word or expression.'}
  for canonical,forms in ALIASES.items():
   if term in forms:term=canonical;break
  if term in self.seen:
   item=next((x for x in self.rows if x.get('lemma')==term),None)
   return {'ok':True,'saved':True,'term':term,'id':item.get('id') if item else None,'existing':True}
  meaning,example=G.get(term,(f'a useful English word or expression chosen by the user',f'The conversation used “{term}” in a way that is worth remembering and practising in future discussions.'))
  meaning,example=_shorten_card(meaning,example)
  item={'term':term,'lemma':term,'kind':'expression' if ' ' in term else 'word','pronunciation':'','pos':'','meaning':meaning,'meaning_zh':'','example':example,'source':'manual'}
  self.seen.add(term);self.m.learn(item);self.rows.append(item);self._publish();self.e('manual_word_saved',term)
  threading.Thread(target=self._enrich,args=(item,self._context()),daemon=True).start()
  return {'ok':True,'saved':True,'term':term,'id':item.get('id')}
 def delete_item(self,index=None,term=''):
  """Delete an item requested by the UI, then publish the authoritative list."""
  try:index=int(index) if index is not None else 0
  except (TypeError,ValueError):index=0
  if 1<=index<=len(self.rows):
   item=self.rows.pop(index-1);self.seen.discard(item.get('lemma',''));self.m.delete_learning_item(item.get('id')) if item.get('id') else self.m.delete_learning_term(item.get('term',''));self._publish();self.e('manual_word_deleted',item.get('term',''));return {'ok':True,'deleted':True,'term':item.get('term',''),'index':index,'id':item.get('id')}
  target=(term or '').strip().lower()
  if target:
   for i,item in enumerate(self.rows):
    if item.get('lemma','').lower()==target or item.get('term','').lower()==target:
     removed=self.rows.pop(i);self.seen.discard(removed.get('lemma',''));self.m.delete_learning_item(removed.get('id')) if removed.get('id') else self.m.delete_learning_term(removed.get('term',''));self._publish();self.e('manual_word_deleted',removed.get('term',''));return {'ok':True,'deleted':True,'term':removed.get('term',''),'index':i+1,'id':removed.get('id')}
  self.e('manual_word_delete_missing',str(index or term or ''));return {'ok':False,'deleted':False,'term':term or '','index':index,'error':'Live Words item not found.'}
 def delete_from_command(self,text):
  """Delete by displayed number or explicit term. Returns a structured result."""
  raw=re.sub(r'\b(?:um+|uh+|erm+|em+)\b',' ',text or '',flags=re.I)
  raw=re.sub(r'\s+',' ',raw).strip()
  verb=r'(?:delete|remove|drop|take out)'
  # Number references: delete number 2 / remove item 2 / delete the second word.
  number_words={'one':1,'first':1,'two':2,'second':2,'three':3,'third':3,'four':4,'fourth':4,'five':5,'fifth':5,'six':6,'sixth':6,'seven':7,'seventh':7,'eight':8,'eighth':8,'nine':9,'ninth':9,'ten':10,'tenth':10,'eleven':11,'eleventh':11,'twelve':12,'twelfth':12,'thirteen':13,'thirteenth':13,'fourteen':14,'fourteenth':14,'fifteen':15,'fifteenth':15,'sixteen':16,'sixteenth':16,'seventeen':17,'seventeenth':17,'eighteen':18,'eighteenth':18,'nineteen':19,'nineteenth':19,'twenty':20,'twentieth':20}
  m=re.search(verb+r'\s+(?:the\s+)?(?:word|expression|item|number)?\s*#?\s*(\d{1,2}|[a-z]+)(?:\s+(?:from|in)\s+(?:the\s+)?(?:live|lab)?\s*words?(?:\s+list)?)?',raw,re.I)
  if m:
   token=m.group(1).lower();index=int(token) if token.isdigit() else number_words.get(token,0)
   if index:
    if 1<=index<=len(self.rows):
     item=self.rows.pop(index-1);self.seen.discard(item.get('lemma',''));self.m.delete_learning_item(item.get('id')) if item.get('id') else self.m.delete_learning_term(item.get('term',''));self._publish();self.e('manual_word_deleted',item.get('term',''));return {'recognized':True,'deleted':True,'term':item.get('term',''),'index':index}
    self.e('manual_word_delete_missing',str(index));return {'recognized':True,'deleted':False,'term':'','index':index}
  # Exact-term references: remove sophisticated from the list.
  m=re.search(verb+r'\s+["“]?(.+?)["”]?(?:\s+(?:from|in)\s+(?:the\s+)?(?:live|lab)?\s*(?:words?|list)(?:\s+list)?)?[.!?]?$',raw,re.I)
  if not m:return {'recognized':False,'deleted':False,'term':'','index':0}
  term=m.group(1).strip(' .!?"“”').lower()
  # avoid treating generic nouns as target
  term=re.sub(r'^(?:word|expression|item)\s+','',term)
  for i,item in enumerate(self.rows):
   if item.get('lemma','').lower()==term or item.get('term','').lower()==term:
    removed=self.rows.pop(i);self.seen.discard(removed.get('lemma',''));self.m.delete_learning_item(removed.get('id')) if removed.get('id') else self.m.delete_learning_term(removed.get('term',''));self._publish();self.e('manual_word_deleted',removed.get('term',''));return {'recognized':True,'deleted':True,'term':removed.get('term',''),'index':i+1}
  self.e('manual_word_delete_missing',term);return {'recognized':True,'deleted':False,'term':term,'index':0}

