"""Local, read-only projection of explicitly authorized result metadata.

`grants` and `plans` are trusted caller-owned inputs, not fields of exports.
This module does not authenticate issuers, read RV, or forecast difficulty.
"""
from datetime import datetime
from hashlib import sha256
import json
import re

FIELDS = {'namespace','trial_id','plan_sha256','cohort','finished_at','outcome','origin'}
CONTEXT = {'property','validity','method','strategy','capability','dependency'}
PLAN = {'task','task_sha256','judge_sha256','family','blocks','cohort','sealed_at','context'}
COHORT = {'model','scaffold','effort','budget'}
SOURCES = {'official':'authorized-offline-export','fixture':'fixture-generator'}
OUTCOMES = {'scientific_pass','scientific_failure','inconclusive','infra_failure','unscored'}


def digest(obj):
    return sha256(json.dumps(obj,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def timestamp(text):
    if not isinstance(text,str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z',text):
        raise ValueError('expected UTC timestamp')
    return datetime.fromisoformat(text)


def token(s):
    return isinstance(s,str) and bool(re.fullmatch(r'[a-zA-Z0-9][-a-zA-Z0-9._:/ >]{0,127}',s))


def labels(obj,keys):
    return isinstance(obj,dict) and obj.keys()==keys and all(token(v) for v in obj.values())


def pairs(items):
    obj=dict(items)
    if len(obj)!=len(items): raise ValueError('duplicate JSON key')
    return obj


def verified_plan(k,p):
    if (not isinstance(p,dict) or p.keys()!=PLAN or digest(p)!=k or not labels(p['context'],CONTEXT)
        or not labels(p['cohort'],COHORT) or not all(token(p[f]) for f in ('task','family'))
        or not isinstance(p['blocks'],list) or not p['blocks'] or not all(token(b) for b in p['blocks'])
        or not all(isinstance(p[f],str) and re.fullmatch(r'[a-f0-9]{64}',p[f]) for f in ('task_sha256','judge_sha256'))):
        raise ValueError('invalid or unmatched generation plan')
    timestamp(p['sealed_at'])
    return p


def excluded_blocks(plans, families, blocks):
    for p in plans.values():
        if p['family'] in families: blocks.update(p['blocks'])
    while True:
        n=len(blocks)
        for p in plans.values():
            if blocks.intersection(p['blocks']): blocks.update(p['blocks'])
        if len(blocks)==n: return blocks


def project(payloads, *, grants, plans, cohort, cutoff, namespace='official', held_families=(), held_blocks=()):
    """Return eligibility-filtered examples. Use verified, frozen dependency groups."""
    if namespace not in SOURCES or not labels(cohort,COHORT): raise ValueError('invalid namespace or cohort')
    plans={k:verified_plan(k,p) for k,p in plans.items()}
    held_blocks=excluded_blocks(plans,set(held_families),set(held_blocks))
    before=timestamp(cutoff); rows=[]; seen=set()
    for raw in payloads:
        if not isinstance(raw,bytes) or len(raw)>8192: raise ValueError('invalid envelope size')
        h=sha256(raw).hexdigest(); grant=grants.get(h)
        if not isinstance(grant,dict) or grant.keys()!={'namespace','scope','approval_id','available_at'} or grant['namespace']!=namespace or grant['scope']!='behavioral-learning' or not token(grant['approval_id']):
            continue
        o=json.loads(raw,object_pairs_hook=pairs)
        if (not isinstance(o,dict) or o.keys()!=FIELDS or not token(o['trial_id'])
            or not labels(o['cohort'],COHORT) or not isinstance(o['outcome'],str) or o['outcome'] not in OUTCOMES):
            raise ValueError('unexpected result schema')
        if o['namespace']!=namespace or o['origin']!=SOURCES[namespace]: raise ValueError('source mismatch')
        if o['trial_id'] in seen: raise ValueError('duplicate trial ID')
        seen.add(o['trial_id'])
        k=o['plan_sha256']; p=plans.get(k) if isinstance(k,str) else None
        if not p or p['cohort']!=o['cohort']:
            raise ValueError('invalid or unmatched generation plan')
        finished=timestamp(o['finished_at'])
        available=timestamp(grant['available_at'])
        if not timestamp(p['sealed_at'])<finished<=available: raise ValueError('invalid plan, outcome or availability chronology')
        if (o['cohort']!=cohort or not available<before
            or held_blocks.intersection(p['blocks']) or o['outcome'] not in {'scientific_pass','scientific_failure'}):
            continue
        rows.append({'namespace':namespace,'trial_id':o['trial_id'],'context':p['context'],
                     'cohort':cohort,'outcome':o['outcome'],'family':p['family'],'blocks':sorted(set(p['blocks'])),
                     'payload_sha256':h,'approval_id':grant['approval_id'],'plan_sha256':k,
                     'finished_at':o['finished_at'],'available_at':grant['available_at']})
    return sorted(rows,key=lambda o:(timestamp(o['finished_at']),o['trial_id']))


def choose(rows, options, *, namespace='fixture'):
    """Use one vote per connected source component for an exact-context policy.

    The score ranks research actions by analogous observed completion, not hard likelihood.
    Gates and candidate order are independently provided by the investigator.
    """
    if namespace not in SOURCES or any(r['namespace']!=namespace for r in rows):
        raise ValueError('mixed or invalid namespaces')
    if len({digest(r['cohort']) for r in rows})>1: raise ValueError('mixed cohorts')
    groups=[]
    for r in rows:
        blocks=set(r['blocks']); merged=[r]; other=[]
        for b,g in groups:
            if blocks.intersection(b):
                blocks.update(b); merged.extend(g)
            else: other.append((b,g))
        groups=other+[(blocks,merged)]
    scores=[]
    for i,o in enumerate(options):
        if not token(o['id']) or not labels(o['context'],CONTEXT) or type(o['gate_passed']) is not bool:
            raise ValueError('invalid candidate metadata')
        if not o['gate_passed']: continue

        support=[]; evidence=[]
        for _,group in groups:
            relevant=[r for r in group if r['context']==o['context']]
            if not relevant: continue
            support.append(sum(r['outcome']=='scientific_pass' for r in relevant)/len(relevant))
            evidence.extend(r['payload_sha256'] for r in relevant)
        scores.append(((1+sum(support))/(2+len(support)),-i,o['id'],sorted(evidence),len(support)))
    if not scores: return {'choice':None,'evidence':[],'independent_blocks':0}
    _,_,choice,evidence,n=max(scores)
    return {'choice':choice,'evidence':evidence,'independent_blocks':n}
