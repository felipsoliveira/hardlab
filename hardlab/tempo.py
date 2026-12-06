"""Campaign wall-time ledger, manually classified; never backdate intervals."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import time

ACTIVE = ('pesquisa', 'autoria', 'validacao', 'implementacao')
CATEGORIES = (*ACTIVE, 'solver', 'espera', 'computacao')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('ledger'); sub = cli.add_subparsers(dest='action', required=True)
    start = sub.add_parser('set'); start.add_argument('activity', choices=CATEGORIES); start.add_argument('label')
    sub.add_parser('stop'); sub.add_parser('report'); sub.add_parser('censor'); a = cli.parse_args()
    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    with closing(sqlite3.connect(a.ledger)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS marks (i INTEGER PRIMARY KEY, activity TEXT, label TEXT, boot TEXT, ns INTEGER, utc_ns INTEGER)')
        if a.action != 'report':
            db.execute('INSERT INTO marks(activity,label,boot,ns,utc_ns) VALUES(?,?,?,?,?)', (
                getattr(a,'activity',None),'censor' if a.action=='censor' else getattr(a,'label',None),boot,time.monotonic_ns(),time.time_ns()))
        rows = [dict(r) for r in db.execute('SELECT * FROM marks ORDER BY i')]
        db.commit()
    elapsed = dict.fromkeys(CATEGORIES,0); closed=[]; censored=[]
    for l,r in zip(rows,rows[1:]):
        k=l['activity']
        if k is None: continue
        if (r['activity'] is None and r['label']=='censor') or l['boot'] != r['boot'] or r['ns'] <= l['ns']:
            censored.append(l['i']); continue
        closed.append(dict(activity=k,label=l['label'],start_ns=l['ns'],end_ns=r['ns'],start_utc_ns=l['utc_ns'],end_utc_ns=r['utc_ns']))
        elapsed[k] += r['ns']-l['ns']
    op = rows[-1] if rows and rows[-1]['activity'] else None
    if op and op['boot'] != boot:
        censored.append(op['i']); op=None
    print(json.dumps(dict(closed=closed,open=op,censored=censored,elapsed_ns=elapsed,active_ns=sum(elapsed[k] for k in ACTIVE))))


if __name__ == '__main__': main()
