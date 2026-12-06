from hardlab.trace_interface import discover


SOURCE = '''
def producer(b):
    view = np.flip(make(b))
    out = []
    best = (999, None)
    for ia in options:
        for ib in options:
            value = view[list(ia)] - ref[list(ib)]
            best = (value, list(zip(ia, ib)))
    out.append(best[1])
    return out

def consumer(new, src):
    for b, result in zip(bins, src):
        view = make(b)
        sink([view[i] for i, j in result])

artifact = producer(params)
run(lambda z: consumer(z, artifact))
'''


def test_infers_unprovided_wrapper_and_tuple_slot_across_calls():
    ships = discover(SOURCE)
    assert len(ships) == 1
    assert ships[0]['wrapper'] == 'np.flip'
    assert ships[0]['slot'] == 0
    assert ships[0]['producer'][0] < ships[0]['consumer'][0]
    assert not discover(SOURCE.replace('view = make(b)', 'view = np.flip(make(b))'))
    assert not discover(SOURCE.replace('consumer(z, artifact)', 'consumer(z, other)'))
    assert not discover(SOURCE.replace('best[1]', 'best[0]'))
    assert not discover(SOURCE.replace('for i, j in result', 'for i, j in elsewhere'))
    assert not discover(SOURCE.replace('view = make(b)', 'view = different(b)'))


def test_alignment_synthesizes_axes_and_abstains_on_ties_or_missing_values():
    import numpy as np
    from hardlab.trace_interface import alignments
    payload = {'both': np.eye(3), 'one': np.ones(3), 'other': np.ones(2)}
    moves = alignments([3.,1.,2.], [1.,2.,3.], payload, ['np.sort'])
    assert [(m['field'],m['axis']) for m in moves] == [('both',0),('both',1),('one',0)]
    assert all(m['order']==[1,2,0] for m in moves)
    assert alignments([3.,1.,2.], [2.,3.,1.], payload, None)[0]['order']==[2,0,1]
    assert not alignments([3.,1.,2.], [2.,3.,1.], payload, ['np.sort'])
    assert not alignments([3.,1.,1.], [1.,1.,3.], payload, None)
    assert not alignments([3.,1.,2.], [1.,2.,4.], payload, None)


def test_sibling_statements_can_export_and_consume_on_the_same_line():
    assert len(discover(SOURCE.replace('params)\nrun(', 'params); run('))) == 1
    assert not discover(SOURCE.replace('artifact = producer(params)\nrun(lambda z: consumer(z, artifact))',
                                       'run(lambda z: consumer(z, artifact)); artifact = producer(params)'))


def test_modal_rebinding_agrees_with_heat_balance_in_isospectral_networks():
    import numpy as np
    from hardlab.thermal_interfaces import network, pack, direct, modal, score
    from hardlab.trace_interface import alignments
    for k,c in network(3,3,9):
        values, view, fields = pack(k,c,17)
        gold = direct(k,c,[0.,.2,1.])
        actions = alignments(values,view,fields,['np.sort'])
        passed = [a for a in actions if score(k,c,view,fields,a,gold)['valid']]
        assert [(a['field'],a['axis']) for a in passed] == [('modes',1)]
        assert np.allclose(modal(fields['modes'],values,gold['frequency']),gold['response'])
        assert not score(k,c,view,fields,None,gold)['valid']


def test_baryon_density_matches_chemical_potential_and_tov_first_law():
    import numpy as np
    from hardlab.stellar_baryons import densities, baryons, pressure_baryons, first_law
    from hardlab.stellar_modes import Background
    for eos,p in [((.14,1.55,.32,.92), .43), ((.155,0.,.36,.36), .43)]:
        n0,n1=densities(eos)
        pt,delta,s0,_=eos
        enthalpy=1+pt/s0+pt
        assert np.isclose(enthalpy/n0(pt),(enthalpy+delta)/n1(pt),atol=1e-12)
        bg=Background(eos,p)
        n=baryons(eos,bg)
        assert n>0
        assert np.allclose(pressure_baryons(eos,p),[n,bg.mass,bg.radius],atol=0,rtol=1e-6)
        assert first_law(eos,p)<2e-4


def test_inventory_distinguishes_physical_phase_from_fictitious_interface():
    import numpy as np
    from hardlab.stellar_baryons import baryons, inventory
    from hardlab.stellar_modes import Background
    for eos in ((.14,1.55,.32,.92),(.14,0.,.32,.32)):
        for p in (.08,.43):
            bg=Background(eos,p)
            core,mantle=inventory(eos,bg)
            assert (core>0.) == (p>eos[0] and eos[1]>0.)
            assert mantle>0.
            assert type(core) is type(mantle) is float
            assert np.isclose(core+mantle,baryons(eos,bg),rtol=1e-12,atol=0.)
