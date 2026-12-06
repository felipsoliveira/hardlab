"""Bounded public-source adapters. Store snapshots, not answers or agent messages in derived rows."""
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime,timezone
import hashlib
import io
import json
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from time import sleep

FS='https://huggingface.co/datasets/openai/frontierscience/resolve/25ed67db7da8f4591484e764008ff585544f5a30/research/test.jsonl'
BIX='https://raw.githubusercontent.com/Future-House/BixBench/49311180bdacb324c596f2e07596c126f2004008/bixbench-v1.5_results/zero_shot_baselines/gpt-4o-grader-openended.csv'
TB='https://stevendillmann.github.io/tb-science-task-dashboard/'
QUERIES={'transport':'tracer diffusion trajectory confinement statistical mechanics', 'spectroscopy':'solid state optical spectrum instrumental broadening uncertainty', 'thermodynamics':'nonideal binary phase coexistence calorimetry activity','scattering':'elastic scattering structural inverse problem orientational disorder','electrochemistry':'electrode impedance transient transport inverse problem', 'mechanics':'material mechanical inverse problem cyclic viscoelastic anisotropy'}
TERMS={
 'transport':r'diffus|tracer|transport|velocity', 'spectroscopy':r'spectroscop|spectrum|infrared|polariza',
 'thermodynamics':r'thermodynam|coexist|calorimetr|phase equilibr', 'scattering':r'scatter|diffraction|crystall',
 'electrochemistry':r'impedance|electrochem|electrode', 'mechanics':r'elastic|viscoelastic|deformation|mechanic',
}


def infer(text):
    v=max(((len(re.findall(rx,text,re.I)),k) for k,rx in TERMS.items()))
    return v[1] if v[0] else 'other'


def fetch(url):
    with urlopen(Request(url,headers={'User-Agent':'HardLabResearch/1.0 (public metadata only)'}),timeout=9) as f:
        raw=f.read(8_000_001)
    if len(raw)>8_000_000:raise ValueError('snapshot above byte limit')
    return raw


def collect(out,dashboard):
    requests={'frontierscience':FS,'bixbench':BIX,**{f'crossref-{k}':'https://api.crossref.org/works?'+urlencode({'query.bibliographic':v,'rows':24,'filter':'from-pub-date:2023-01-01','select':'DOI,title,published,URL'}) for k,v in QUERIES.items()}}
    meta={}; rows=[]; ids=set()
    def add(**r):
        if r['id'] not in ids:rows.append(r); ids.add(r['id'])
    def receive(pair):
        k,u=pair
        try:return k,u,fetch(u),None
        except HTTPError as e:
            if e.code==429:
                sleep(1.5)
                try:return k,u,fetch(u),None
                except (OSError,ValueError) as retry:return k,u,None,str(retry)
            return k,u,None,str(e)
        except (OSError,ValueError) as e:return k,u,None,str(e)
    (out/'snapshots').mkdir(mode=0o700)
    with ThreadPoolExecutor(max_workers=2) as pool:received=list(pool.map(receive,requests.items()))
    local_ok=dashboard.is_file() and dashboard.stat().st_size<=64_000_000
    received.append(('tb-science',TB,dashboard.read_bytes() if local_ok else None,None if local_ok else 'missing/oversized local dashboard'))
    for key,url,raw,error in received:
        count=len(rows); prov=dict(url=url,observed_utc=datetime.now(timezone.utc).isoformat(),error=error)
        if error:meta[key]=prov; continue
        (out/'snapshots'/key).write_bytes(raw); prov['sha256']=hashlib.sha256(raw).hexdigest()
        if key=='tb-science':
            d=json.loads(raw); prov['snapshot_time']=d.get('generated_at'); prov['scope']='public dashboard snapshot; aggregate labels not pooled'
            for typ in ('prs','fixes','proposals'):
                for r in d.get(typ,[]):
                    text=' '.join((r.get('title') or '',(r.get('body') or '')[:3000])); id=f'tb:{typ}:{r["number"]}'; trials=r.get('trials') or {}
                    fields=dict(source=key,kind='proposal' if typ=='proposals' else 'task',family=infer(text),group=r.get('subfield'),text=text,url=r.get('url'),version=r.get('head_sha'),trial_source=trials.get('url'),date=trials.get('at'))
                    add(id=id,**fields)
                    # Display labels can omit reasoning/runtime; these remain descriptive and not calibration-grade cohorts.
                    for i,a in enumerate(trials.get('by_model') or []):
                        y=[x for x in a.get('results',[]) if x in ('pass','fail')]
                        if y:add(id=f'{id}:report:{i}',**fields,passes=y.count('pass'),attempts=len(y),reported_cohort=a.get('display') or a.get('model'))
        elif key=='frontierscience':
            prov['scope']='Research; problem, not rubric or model outcome'; prov['license']='Apache-2.0 per dataset card'
            for i,l in enumerate(raw.splitlines()):
                r=json.loads(l); text=r['problem']; add(id=f'fs:{i}',source=key,kind='task',family=infer(text),group=r['task_group_id'],text=text,url=url)
        elif key=='bixbench':
            prov['scope']='v1.5 open-ended zero-shot GPT-4o; subject to published verifier; not a current terminal-agent cohort'; prov['license']='Apache-2.0 repository; underlying capsule rights separate'
            for r in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
                x=r['correct']; id=r['uuid']; assert x in ('False','True'); text=r['question']; add(id=f'bix:{id}',source=key,kind='task',family=infer(text),text=text,group=id.rsplit('-q',1)[0],passes=int(x=='True'),attempts=1,cohort='gpt-4o|zero-shot|openended|v1.5',grader=r['evaluation_mode'],url=url)
        else:
            prov['scope']='Crossref bibliographic metadata only; no full text or outcomes'
            for r in json.loads(raw)['message']['items']:
                if r.get('title') and r.get('DOI'):add(id='doi:'+r['DOI'].lower(),source='crossref',kind='paper',family=key.removeprefix('crossref-'),text=r['title'][0],url='https://doi.org/'+r['DOI'],published=r.get('published',{}).get('date-parts'))
        prov['records_added']=len(rows)-count; meta[key]=prov
    return rows,meta
