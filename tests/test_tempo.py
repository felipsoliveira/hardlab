import json
import subprocess
import sys


def test_switch_records_disjoint_time_and_does_not_count_open_interval(tmp_path):
    path = tmp_path / 'clock.sqlite'
    def event(*args):
        p = subprocess.run([sys.executable, '-m', 'hardlab.tempo', str(path), *args], capture_output=True, text=True, check=True)
        return json.loads(p.stdout)
    event('set', 'pesquisa', 'fontes')
    event('set', 'espera', 'download')
    event('set', 'implementacao', 'core')
    r = event('report')
    assert r['open']['activity'] == 'implementacao'
    assert [i['activity'] for i in r['closed']] == ['pesquisa', 'espera']
    a,b = r['closed']
    assert a['start_ns'] < a['end_ns'] == b['start_ns'] < b['end_ns']
    assert r['active_ns'] == a['end_ns'] - a['start_ns']
    event('stop')
    assert event('report')['open'] is None
    mark = event('set', 'autoria', 'interrupted')['open']
    r = event('censor')
    assert r['open'] is None and r['censored'] == [mark['i']]
    assert r['elapsed_ns']['autoria'] == 0
