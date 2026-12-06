"""Static, conservative view of versioned files in archived Python snippets."""
import ast
import re


def snippets(events):
    for e in events:
        i=e.get('item',{})
        if e.get('type')!='item.completed' or i.get('type')!='command_execution' or i.get('exit_code')!=0:
            continue
        for m in re.finditer(r"<<\s*['\"]?(\w+)['\"]?[^\n]*\n(.*?)^\1(?:\s|[\"']|$)",i['command'],re.M|re.S):
            try:
                ast.parse(m[2])
            except SyntaxError:
                continue
            yield i['id'],m[2]


def lineage(records):
    files, out = {}, []
    for event,code in records:
        tree=ast.parse(code)
        calls=sorted((n for n in ast.walk(tree) if isinstance(n,ast.Call)),key=lambda n:(n.lineno,n.col_offset))
        for call in calls:
            if not call.args or not isinstance(call.args[0],ast.Constant) or not isinstance(call.args[0].value,str):
                continue
            path=call.args[0].value
            f=call.func
            if isinstance(f,ast.Name) and f.id=='open':
                mode=call.args[1] if len(call.args)>1 else ast.Constant('r')
                if not isinstance(mode,ast.Constant) or not isinstance(mode.value,str):
                    continue
                kind='write' if any(c in mode.value for c in 'wax') else 'read'
            elif isinstance(f,ast.Attribute) and f.attr in ('save','savez','savetxt','load','loadtxt'):
                kind='write' if f.attr.startswith('save') else 'read'
            else:
                continue
            version, prev=files.get(path,(0,None))
            if kind=='write':
                version+=1
                files[path]=(version,event)
            out.append({'event':event,'line':call.lineno,'path':path,'mode':kind,'version':version,
                        'writer':event if kind=='write' else prev,'previous_writer':prev if kind=='write' else None})
    return out
