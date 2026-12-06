"""Attach separately approved observed research metadata to already eligible outcomes.

Pure, offline, no trajectories or artifact bytes. Caller supplies rows from
`official_experience.project` for the SAME cutoff and their trusted approvals.
This adapter neither authenticates reviewers nor changes the selection policy.
"""
from hashlib import sha256
import json
import re

from .official_experience import SOURCES, pairs, timestamp, token

FIELDS = {'namespace','result_sha256','reviewed_at','source_blocks','steps','costs'}
STEPS = {'id','method','discovery','state','trace_sha256','step_id','artifact_sha256','requires'}
COSTS = {'agent_wall_s','author_active_s','compute_cpu_s','cost_micro_brl'}
DISCOVERY = {'observed-autonomous','provided','unknown'}
STATES = {'supported','failed','undetermined'}


def hexdigest(x):
    return isinstance(x,str) and bool(re.fullmatch(r'[a-f0-9]{64}',x))


def tokens(raw, limit):
    return isinstance(raw,list) and len(raw)<=limit and all(token(x) for x in raw) and len(set(raw))==len(raw)


def check(a,row):
    blocks = a['source_blocks']
    if not tokens(blocks, 64) or not blocks or not set(blocks)<=set(row['blocks']):
        raise ValueError('unregistered or invalid annotation source blocks')
    if not isinstance(a['steps'],list) or len(a['steps'])>48:
        raise ValueError('unexpected step list')
    done = set()
    for s in a['steps']:
        if (not isinstance(s,dict) or s.keys()!=STEPS or not all(token(s[k]) for k in ('id','method','step_id'))
                or not isinstance(s['discovery'],str) or s['discovery'] not in DISCOVERY
                or not isinstance(s['state'],str) or s['state'] not in STATES
                or not hexdigest(s['trace_sha256']) or (s['artifact_sha256'] is not None and not hexdigest(s['artifact_sha256']))):
            raise ValueError('unexpected step schema')
        if s['id'] in done or not tokens(s['requires'],48) or not set(s['requires'])<=done:
            raise ValueError('invalid step dependency or duplicate step')
        done.add(s['id'])
    cost = a['costs']
    if (not isinstance(cost,dict) or cost.keys()!=COSTS
            or any(x is not None and (type(x) is not int or not 0<=x<=2**53-1) for x in cost.values())):
        raise ValueError('invalid costs')


def attach(rows, payloads, *, grants, cutoff, namespace='official'):
    """Return joined rows only. Annotation absence is missing evidence, not failure."""
    before = timestamp(cutoff)
    if namespace not in SOURCES:
        raise ValueError('invalid namespace')
    eligible = {}
    for row in rows:
        h = row['payload_sha256']
        if row['namespace'] != namespace or not hexdigest(h) or h in eligible:
            raise ValueError('invalid or duplicate projected result')
        if timestamp(row['available_at'])<before:
            eligible[h] = row
    out = {}
    for raw in payloads:
        if not isinstance(raw,bytes) or len(raw)>16384:
            raise ValueError('invalid annotation envelope size')
        h = sha256(raw).hexdigest()
        g = grants.get(h)
        if (not isinstance(g,dict) or g.keys()!={'namespace','scope','approval_id','available_at'}
                or g['scope']!='observed-research-metadata' or g['namespace']!=namespace or not token(g['approval_id'])):
            continue
        available = timestamp(g['available_at'])
        if available >= before:
            continue
        a = json.loads(raw,object_pairs_hook=pairs)
        if not isinstance(a,dict) or a.keys()!=FIELDS or not hexdigest(a['result_sha256']):
            raise ValueError('unexpected annotation schema')
        if a['namespace']!=namespace:
            raise ValueError('annotation namespace mismatch')
        k = a['result_sha256']
        if k not in eligible:
            continue
        row = eligible[k]
        if not timestamp(row['finished_at'])<=timestamp(a['reviewed_at'])<=available:
            raise ValueError('invalid annotation chronology')
        if k in out:
            raise ValueError('multiple visible annotations for the same result; resolve review outside projection')
        check(a,row)
        out[k] = {'result':row,'observed':a, 'annotation_sha256':h,
                  'annotation_approval_id':g['approval_id'],'annotation_available_at':g['available_at']}
    return [out[k] for k in eligible if k in out]
