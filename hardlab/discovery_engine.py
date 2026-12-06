"""Research discovery cycle: public evidence -> calibration -> competing concept searches.

No model calls or publication. Concepts are hypotheses, not solver-ready tasks.
"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import random
import re

from .discovery_sources import collect

# Each family's instrument and intervention act on the same physical observable.
FAMILIES = {
    'transport': ('Prever transporte de traçador inerte fora das condições de medida', ['memória finita de velocidade','confinamento anisotrópico','heterogeneidade de mobilidade','modos lentos de relaxação'], ['trajetórias em dois tamanhos','fluxo e correlação temporal','trajetórias iniciadas em duas populações'], ['mudança de geometria','mudança de janela temporal','inversão do gradiente']),
    'spectroscopy': ('Prever o espectro de um material inerte em outro instrumento', ['populações térmicas','acoplamento entre modos','alargamento heterogêneo','superposição coerente'], ['espectros em duas polarizações','calibração espectral e série de temperatura','espectros e medidas temporais'], ['resolução inédita','polarização rotacionada','novo protocolo térmico']),
    'thermodynamics': ('Prever coexistência em uma mistura não reativa', ['não idealidade da mistura','múltiplas fases concorrentes','composição com associação reversível','termo termodinâmico dependente da temperatura'], ['calorimetria e atividade','equilíbrio e entalpia','atividade em duas trajetórias de temperatura'], ['temperatura não reservada no ajuste','mudança de composição global','nova pressão']),
    'scattering': ('Reconstruir e prever espalhamento de um sólido inerte', ['domínios orientados','fatores de ocupação','desordem correlacionada','mistura de fases'], ['espalhamento em duas geometrias','série angular e calibrante','dois contrastes instrumentais'], ['nova incidência','mudança de contraste','faixa de ângulos distinta']),
    'electrochemistry': ('Prever resposta temporal de um eletrodo inerte', ['transporte difusivo','capacitância distribuída','heterogeneidade de superfície','memória de adsorção'], ['impedância e transiente','dois protocolos de potencial','corrente e calibrante de fundo'], ['sequência nova de pulsos','mudança de temperatura','geometria distinta']),
    'mechanics': ('Prever resposta de um sólido passivo sob carregamento novo', ['relaxação dependente da frequência','anisotropia induzida por orientação','interface com deslizamento','dissipação com memória'], ['carga cíclica e resposta espacial','dois históricos de carregamento','medidas de deformação e força'], ['trajetória de carga não proporcional','mudança da condição de contorno','inversão da ordem dos pulsos']),
}
FEATURES = {
    'inference': r'infer|identif|reconstruct|estimate|recuper|inferência',
    'validation': r'validat|cross.check|uncertaint|verif|calibr|incerteza',
    'transfer': r'held.out|unseen|extrapolat|generaliz|transfer|inédit|distint|fora das|mudança',
    'composition': r'coupl|interact|joint|integrat|coex|acopla|conjunt',
    'heterogeneous': r'multimodal|combined|heterogene|complement|\bduas\b|\bdois\b|\b and \b',
    'shortcut': r'\bgiven (the|a)\b|fourn|fornecid|use (the|a) (formula|package|function)',
    'derivation': r'deriv|analytic|proof|demonstr|mathemat',
    'model_choice': r'compar|competing|select|distingu|falsif|contrast',
}


def features(text):return [int(bool(re.search(p,text,re.I))) for p in FEATURES.values()]


def historical(rows):
    """Benchmark/cohort-stratified grouped CV; never transport probabilities to new tasks."""
    from collections import defaultdict
    import numpy as np
    from .dificuldade import folds_por_grupo, ridge, brier, logloss
    groups=defaultdict(list); result=[]
    for r in rows:
        if r.get('attempts') and r.get('cohort'):groups[r['source'],r['cohort']].append(r)
    for (source,cohort),rr in sorted(groups.items()):
        labels=[r.get('group') or r['family'] for r in rr]
        if len(rr)<30 or len(set(labels))<5:continue
        x=np.array([features(r['text']) for r in rr]); s=np.array([r['passes'] for r in rr]); n=np.array([r['attempts'] for r in rr]);
        if not 0<s.sum()<n.sum():continue
        a=np.empty(len(rr)); z=np.empty(len(rr)); folds=folds_por_grupo(labels,5)
        for fold in folds:
            rest=np.setdiff1d(np.arange(len(rr)),fold); assert not {labels[i] for i in rest}&{labels[i] for i in fold}
            a[fold]=(1+s[rest].sum())/(2+n[rest].sum()); z[fold]=np.clip(ridge(x[rest],s[rest]/n[rest],lam=10)(x[fold]),.02,.98)
        result.append(dict(source=source,cohort=cohort,tasks=len(rr),attempts=int(n.sum()),groups=len(set(labels)),frequency={'brier':brier(s,n,a),'logloss':logloss(s,n,a)},ridge={'brier':brier(s,n,z),'logloss':logloss(s,n,z)},oof_delta_brier=brier(s,n,z)-brier(s,n,a)))
    return result


def cycle(evidence,*,seed=42,population=600):
    ids={r['id'] for r in evidence}
    if len(ids)!=len(evidence) or not 100<=population<=2500:raise ValueError('duplicate IDs or population outside 100..2500')
    rng=random.Random(seed); index=defaultdict(list); encoded={r['id']:features(r['text']) for r in evidence}
    for r in evidence:
        if r['family'] in FAMILIES:index[r['family']].append(r)
    specs=list(product(FAMILIES,range(4),range(3),range(3),range(4)))
    rng.shuffle(specs); chosen=specs[:population]; census={}; reports={}
    for fam,m,o,t,c in chosen:
        q,mechanisms,probes,transfer=FAMILIES[fam]; mode=mechanisms[m]; sensor=probes[o]; target=transfer[t]
        controls=('repetir apenas o mesmo observável','controle com contraste independente','calibração ortogonal e teste de identificabilidade','ajuste flexível sem controle de transferência')
        refs=sorted(index[fam],key=lambda r:(r['kind']!='paper',r['id']))
        # Only description-time features enter the relevance comparison. Outcomes
        # can affect weighting after matching, but are never features or priors.
        axes=((0,3),(1,4),(2,6),(3,7))
        relevant={*axes[m],*( (4,),(1,6),(0,7) )[o],*( (2,),(3,),(7,) )[t]}
        similarity=lambda row:sum(encoded[row['id']][i] for i in relevant)/len(relevant)
        evidence_order=sorted(refs,key=lambda r:(-similarity(r),r['id']))
        contrasts=[r for r in evidence_order if (r.get('attempts') or 0)>=2 and r['passes']<r['attempts'] and similarity(r)>0][:3]
        papers=[r for r in evidence_order if r['kind']=='paper'][:3]; rejected=c in (0,3)
        cid=f'{fam}-{m}{o}{t}{c}'; fingerprint=f'{fam}-{m}{o}{t}'
        if rejected:
            objection='A mesma leitura não falsifica erro de modelo.' if c==0 else 'Mais parâmetros sem reserva independente não identificam transferência.'
        else:objection=f'Para distinguir {mode} de um efeito do instrumento, confirme que {sensor} quebra a degenerescência; exija controle cuja troca de modelo altere {target}.'
        mean_paper=sum(map(similarity,papers))/3; guide=2*sum(map(similarity,contrasts))+mean_paper+int(c==2)*.5
        control=mean_paper+int(c==1)*.5; without_outcomes=mean_paper+int(c==2)*.5
        d=dict(id=cid,family=fam,scientific_goal=q,mechanism_hypothesis=mode,observations=sensor,reserved_intervention=target,control=controls[c],needs_oracle=True,agent_pass_probability=None,status='discard' if rejected else 'needs_identifiability_and_oracle',evidence=[r['id'] for r in papers[:2]+contrasts[:2]],debate=[
          dict(role='proponente',claim=f'Inferir se {mode} explica {sensor}, desafiando a previsão com {target}.'),
          dict(role='critico',claim=objection),
          dict(role='arbitro',claim='Descartar este recorte.' if rejected else 'Avançar somente se a referência independente recuperar o efeito a partir das entradas públicas e o controle negativo separar as hipóteses; dificuldade empírica ainda desconhecida.')])
        reports[cid]=d
        if not rejected:census[cid]=(fam,control,guide,fingerprint,without_outcomes)
    def select(k):
        return [min((i for i,v in census.items() if v[0]==f),key=lambda i:(-census[i][k],i)) for f in FAMILIES]
    a,b,no=select(1),select(2),select(4)
    return dict(seed=seed,source_counts=dict(Counter(r['source'] for r in evidence)),population=len(chosen),candidate_space=len(specs),rejections=len(chosen)-len(census),shortlist=[reports[i] for i in b],all_reviews=list(reports.values()),policy_comparison=dict(both_ran=True,literature=a,evidence_conditioned=b,without_evaluation_outcomes=no,outcomes_changed_choices=sum(i!=j for i,j in zip(b,no)),changed_recipe=sum(i!=j for i,j in zip(a,b)),changed_science=sum(census[i][3]!=census[j][3] for i,j in zip(a,b)),verdict='offline choices only; no yield estimate'),inference_sessions=0)


def validity_frontier(cards, checks, observed=()):
    """Compile methods/conditions into auditable generation contracts, never forecasts."""
    ids=[c['id'] for c in cards]
    if len(set(ids))!=len(ids):raise ValueError('duplicate method card')
    demonstrated={x['primitive']:x['receipt'] for x in observed}
    proposals=[]
    for c in cards:
        if not c['sources'] or len(c['mechanisms'])<2 or not c['chain']:
            raise ValueError(f'incomplete scientific hypotheses: {c["id"]}')
        if any(a[1]!=b[0] for a,b in zip(c['chain'],c['chain'][1:])):
            raise ValueError(f'broken scientific dependency: {c["id"]}')
        missing=sorted(set(c['requires'])-set(c['supplied']))
        observed_checks=checks.get(c['validated_with'],{}) if c['validated_with'] else {}
        failed=sorted(k for k,v in observed_checks.items() if v is not True)
        state=('data_gate' if missing else 'not_run' if not observed_checks else
               'no_go' if failed else 'needs_human_review')
        avoid=demonstrated.get(c['demonstrated_primitive'])
        proposals.append(dict(id=c['id'],family=c['family'],question=c['question'],sources=c['sources'],
                              hypotheses=c['mechanisms'],dependencies=c['chain'],baseline=c['baseline'],
                              reference=c['alternative'],reserved_intervention=c['intervention'],falsifier=c['falsifier'],
                              missing_assets=missing,failed_checks=failed,state=state,
                              authorship_focus=('linked_validity_over_isolated_primitive' if avoid else 'literature_validity'),
                              historical_receipt=avoid,agent_pass_probability=None))
    return dict(proposals=proposals,dispatch=False)


def workflow_readiness(*, science, data, verifier, comparator_passed):
    """Separate evaluability from method simplicity and unmeasured difficulty."""
    gates={'invalid_science':science,'insufficient_data':data,'invalid_verifier':verifier}
    state=next((name for name,ok in gates.items() if ok is False),'unverified' if any(ok is not True for ok in gates.values()) else 'human_review_ready')
    return dict(state=state,comparator_passed=comparator_passed,difficulty='unmeasured',dispatch=False)


def compose_workflows(assets, methods, observations=(), known=(), *, max_steps=3):
    """Join evidence-carrying operations on compatible scientific quantities.

    Research recipes, not a solver or a difficulty estimator. Groups are
    analyst-attested acquisition conditions, never inferred from row names.
    """
    if not 1 <= max_steps <= 5 or any(len({x['id'] for x in seq}) != len(seq) for seq in (assets, methods)):
        raise ValueError('invalid workflow inventory')
    recipes=[]
    by_input=defaultdict(list)
    for m in sorted(methods,key=lambda x:x['id']):
        if m['sources']:
            by_input[m['input']].append(m)

    def walk(a, target, path, visited, train, held):
        if len(path)==max_steps:
            return
        for m in by_input[target]:
            if m['output'] in visited or not set(m['axes']).issubset(a['axes']):
                continue
            route=(*path,m)
            if m.get('terminal'):
                ops=[x['id'] for x in route]
                signature='|'.join((','.join(sorted(a['axes'])), *ops, m['output']))
                risks={x.get('risk') for x in route} - {None}
                links=[o for o in observations if o['risk'] in risks and o['receipt']]
                recipes.append(dict(asset=a['id'],signature=signature,operations=ops,train=train,held=held,
                    source_refs=sorted(set(a['sources']).union(*(x['sources'] for x in route))),
                    checks=sorted(set(a['checks']).union(*(x['checks'] for x in route), (o['probe'] for o in links))),
                    historical_receipts=sorted({o['receipt'] for o in links}),
                    unseen_composition=signature not in known,state='research_only'))
            else:
                walk(a,m['output'],route,visited|{m['output']},train,held)

    for a in sorted(assets,key=lambda x:x['id']):
        groups,held=set(a['groups']),set(a['held'])
        if not held or not held < groups or not a['sources']:
            continue
        walk(a,a['state'],(),{a['state']},sorted(groups-held),sorted(held))
    return dict(recipes=recipes,dispatch=False)


def transport_evidence(model_error, omission_error, tolerance, reference_delta):
    """Decide whether the proposed observable actually needs transported state."""
    from math import isfinite

    if reference_delta is None:
        status='reference_unresolved'
    elif not all(isfinite(x) and x>=0 for x in (model_error,omission_error,tolerance,reference_delta)) or tolerance<=0:
        raise ValueError('invalid measured errors')
    elif model_error-reference_delta>tolerance:
        status='reference_model_fails'
    elif model_error+reference_delta>tolerance or abs(omission_error-tolerance)<=reference_delta:
        status='boundary_unresolved'
    else:
        status='physical_consequence' if omission_error>tolerance else 'shortcut_passes'
    return dict(status=status, agent_pass_probability=None, dispatch=False)


def choose_research_cut(cuts, observed, *, budget):
    """Same author budget and feasibility; preserve an evidence-backed decision if possible.

    Priority is authored scientific utility, not an estimate of agent difficulty.
    No plan constitutes an authorization to dispatch an evaluation.
    """
    if len({c['id'] for c in cuts})!=len(cuts) or any(c['cost']<=0 for c in cuts):
        raise ValueError('invalid cut portfolio')
    eligible=[c for c in cuts if c['cost']<=budget and c['author_kernel_ok'] is True]
    decisions={x['decision'] for x in observed if x['evidence']}
    def key(c):
        return (-len(decisions.intersection(c['preserves'])),-c['scientific_priority'],c['cost'],c['id'])
    chosen=min(eligible,key=key,default=None)
    matched=[x for x in observed if chosen is not None and x['decision'] in chosen['preserves'] and x['evidence']]
    return dict(chosen=chosen,eligible=sorted(c['id'] for c in eligible),matched=matched,
                scientific_pilot_gate=bool(chosen and chosen['pilot_ready'] is True),pilot_allowed=False,
                dispatch=False,agent_pass_probability=None)


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--out',required=True,type=Path); p.add_argument('--dashboard',type=Path,default=Path('data/externos/tb-science-dashboard/data.json')); p.add_argument('--population',type=int,default=600); p.add_argument('--seed',type=int,default=42); p.add_argument('--replay',type=Path); a=p.parse_args()
    a.out.mkdir(mode=0o700,parents=False,exist_ok=False)
    rows,source=collect(a.out,a.dashboard) if not a.replay else (json.loads((a.replay/'evidence.json').read_bytes()),json.loads((a.replay/'sources.json').read_bytes()))
    def save(name,x):
        with (a.out/name).open('x') as f:json.dump(x,f,indent=2,ensure_ascii=False,allow_nan=False); f.write('\n')
    save('evidence.json',rows); save('sources.json',source)
    x=cycle(rows,seed=a.seed,population=a.population); x['calibration']=historical(rows); x['evidence_sha256']=sha256((a.out/'evidence.json').read_bytes()).hexdigest(); save('round.json',x)
    print(json.dumps({k:v for k,v in x.items() if k not in ('all_reviews','shortlist')},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
