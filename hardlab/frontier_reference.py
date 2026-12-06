"""Structural audit. Public benchmark text, answers and code never go into a fitted model."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
from collections import Counter
from zipfile import ZipFile

import numpy as np
from sklearn.dummy import DummyClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import LeaveOneGroupOut
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score

COHORT='gpt-5.6-sol (codex)'
FEATURES=('solver_python_modules','judge_python_modules','solver_import_families','judge_calls','judge_control_nodes','solver_linear_algebra','solver_optimization','judge_recomputes','judge_invariants')


def population(archive, dashboard):
    z=ZipFile(archive); root=z.namelist()[0]; paths={n[len(root):]:n for n in z.namelist()}; rows=[]
    for pr in json.loads(dashboard.read_bytes())['prs']:
        d=pr.get('task_dir'); trial=pr.get('trials');
        if pr['state']!='merged' or not d or not trial or f'{d}/task.toml' not in paths:continue
        # Focus on physical/non-biological science and its computational counterparts.
        if d.split('/')[1] not in {'physical-sciences','mathematical-sciences','engineering-sciences','earth-sciences'}:continue
        m=next((x for x in trial['by_model'] if x['display']==COHORT),None)
        if not m:continue
        labels=[x for x in m['results'] if x in ('pass','fail')]
        if len(labels)<2:continue
        packages={k:[(n,z.read(v)) for n,v in paths.items() if n.startswith(f'{d}/{k}/') and n.endswith('.py')] for k in ('solution','tests','verifier')}
        def trees(parts):
            for n, raw in parts:
                try:yield ast.parse(raw,filename=n)
                except (SyntaxError,ValueError):continue
        a=list(trees(packages['solution'])); b=list(trees(packages['tests']+packages['verifier']))
        def names(t):return {x.func.attr if isinstance(x.func,ast.Attribute) else getattr(x.func,'id','') for p in t for x in ast.walk(p) if isinstance(x,ast.Call)}
        imports={x.module.split('.')[0] for p in a for x in ast.walk(p) if isinstance(x,ast.ImportFrom) and x.module} | {k.name.split('.')[0] for p in a for x in ast.walk(p) if isinstance(x,ast.Import) for k in x.names}
        v=[len(a),len(b),len(imports),len(names(b)),sum(isinstance(x,(ast.For,ast.While,ast.If)) for p in b for x in ast.walk(p)),int(bool(names(a)&{'eig','eigh','solve','svd','lstsq','eigsh'})),int(bool(names(a)&{'least_squares','minimize','linprog','milp','differential_evolution'})),int(bool(names(b)&{'solve','simulate','integrate','evaluate','recompute','eigh','least_squares'})),int(bool(names(b)&{'allclose','assert_allclose','isclose','isfinite','det','norm'}))]
        members=[(n,hashlib.sha256(z.read(f)).hexdigest()) for n,f in sorted(paths.items()) if n.startswith(d+'/') and not f.endswith('/')]
        rows.append(dict(pr=pr['number'],path=d,domain=d.split('/')[1],source=trial['url'],reported_at=trial.get('at'),pr_head=pr['head_sha'],fix_count=len(pr.get('fix_rows') or []),revision_join='path-only',cohort=COHORT,labels=labels,excluded=len(m['results'])-len(labels),tree_digest=hashlib.sha256(json.dumps(members).encode()).hexdigest(),file_count=len(members),structure=v))
    assert len({r['path'] for r in rows})==len(rows)
    return rows


def compare(rows):
    # Label is a task with at least one observed pass, not an estimate of easy.
    X=np.array([r['structure'] for r in rows]); y=np.array(['pass' in r['labels'] for r in rows]); g=[r['domain'] for r in rows]
    out={}; details={}
    for name, model in [('frequency',DummyClassifier(strategy='prior')),('ridge',make_pipeline(StandardScaler(),LogisticRegression(C=.2))),('mlp',make_pipeline(StandardScaler(),MLPClassifier(hidden_layer_sizes=(12,6),alpha=2,solver='lbfgs',max_iter=1000,random_state=12)))]:
        p=np.zeros(len(y));
        for i,j in LeaveOneGroupOut().split(X,y,g):
            model.fit(X[i],y[i]);p[j]=model.predict_proba(X[j])[:,1]
        p=np.clip(p,.01,.99)
        out[name]=dict(brier=brier_score_loss(y,p),log_loss=log_loss(y,p,labels=[False,True]),auc=roc_auc_score(y,p),by_domain={k:dict(n=sum(x==k for x in g),brier=brier_score_loss(y[np.array(g)==k],p[np.array(g)==k])) for k in sorted(set(g))})
        details[name]=p.tolist()
    subset=lambda sel:np.median(X[sel],axis=0).tolist() if sel.any() else None
    return dict(metrics=out,heldout_predictions=details,feature_medians={'all_fail':subset(~y),'any_pass':subset(y)},observed_groups=dict(Counter(g)),all_fail=int(sum(~y)),any_pass=int(sum(y)),majority_pass=sum(r['labels'].count('pass')>len(r['labels'])/2 for r in rows))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('archive',type=Path);p.add_argument('dashboard',type=Path);p.add_argument('output',type=Path);x=p.parse_args()
    rows=population(x.archive,x.dashboard)
    with x.output.open('x') as f:json.dump(dict(features=FEATURES,rows=rows,comparison=compare(rows),inputs={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in [x.archive,x.dashboard]}),f,indent=2,allow_nan=False)
