"""Small paired-experience learner; motifs guide a typed recipe search."""
from collections import Counter, defaultdict
from math import log, sqrt
import re


def motifs(chain):
    return {tuple(chain[i:i+n]) for n in (2,3) for i in range(len(chain)-n+1)}


def learn(rows):
    votes = defaultdict(lambda: defaultdict(set))
    for row in rows:
        outcome = row['outcome']
        if outcome not in (-1, 0, 1):
            raise ValueError('invalid paired outcome')
        if outcome:
            l, r = map(motifs, (row['left'], row['right']))
            for m in l-r:
                votes[m][row['origin']].add(outcome)
            for m in r-l:
                votes[m][row['origin']].add(-outcome)
    result = {}
    for m, origins in votes.items():
        pos = sorted(k for k,v in origins.items() if v == {1})
        neg = sorted(k for k,v in origins.items() if v == {-1})
        if len(pos) >= 2 and len(pos) > len(neg):
            result[m] = {'score':len(pos)-len(neg), 'supports':pos, 'opposes':neg}
    return result


def acquire(cards, assets, prior):
    eligible = [c for c in cards if set(c['needs']) <= set(assets)]
    if not eligible:
        raise ValueError('no eligible recipe')
    return min(eligible, key=lambda r:(-sum(prior[m]['score'] for m in motifs(r['chain']) & prior.keys()),
                                       len(r['chain']), r['id']))


def retrieve(question, cards):
    def tokens(s):
        return Counter(re.findall(r'[a-z][a-z0-9]+', s.lower()))
    docs = [tokens(card['text']) for card in cards]
    df = Counter(w for d in docs for w in d)
    def vector(tokens):
        return {w:f*(1+log((1+len(docs))/(1+df[w]))) for w,f in tokens.items()}
    def norm(v):
        return sqrt(sum(x*x for x in v.values())) or 1
    q = vector(tokens(question))
    def similarity(d):
        v = vector(d)
        return sum(v[k]*q[k] for k in sorted(v.keys() & q.keys()))/(norm(v)*norm(q))
    scores = {card['id']:similarity(d) for card,d in zip(cards, docs, strict=True)}
    return min(cards, key=lambda card:(-scores[card['id']],card['id'])), scores
