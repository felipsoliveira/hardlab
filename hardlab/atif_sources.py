"""Read literal Python from ATIF tool requests without executing or extracting it."""
import ast
import re

_HERE=re.compile(r"<<\s*['\"]?(\w+)['\"]?[^\n]*\n(.*?)^\1(?:\s|[\"']|$)",re.M|re.S)
_ADD=re.compile(r'^\*\*\* Add File: [^\n]+\.py\n((?:\+[^\n]*(?:\n|$))+)',re.M)


def python_fragments(call):
    args=call.get('arguments')
    if not isinstance(args,dict):
        return
    raw=[m[2] for m in _HERE.finditer(args.get('command') or '')]
    raw.extend('\n'.join(line[1:] for line in m[1].splitlines()) for m in _ADD.finditer(args.get('patchText') or ''))
    for s in raw:
        try:
            tree=ast.parse(s)
        except (SyntaxError, ValueError):
            continue
        if tree.body:
            yield s
