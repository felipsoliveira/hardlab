from hardlab.atif_sources import python_fragments


def test_only_complete_python_fragments_from_tools_are_inspected():
    calls=[{'arguments':{'command':"python - <<'PY'\ndef f(): return 1\nPY"}},
           {'arguments':{'patchText':'*** Begin Patch\n*** Add File: one.py\n+x = 2\n*** Add File: old.txt\n+hello\n*** Update File: old.py\n@@\n+wrong = 99\n*** End Patch'}},
           {'arguments':{'command':"cat <<END\nbroken(\nEND"}}]
    assert [s.strip() for c in calls for s in python_fragments(c)] == ['def f(): return 1','x = 2']
