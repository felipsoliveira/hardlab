"""Bounded static inference of a serialized selector's coordinate system."""
import ast
from collections import defaultdict
from typing import TypeGuard


def _bindings(scope):
    out = defaultdict(list)
    for n in ast.walk(scope):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            out[n.targets[0].id].append(n)
    return out


def _candidates(bindings, expr, use):
    if not isinstance(expr, ast.Name):
        return [expr]
    return [a.value for a in bindings[expr.id]
            if (a.end_lineno or a.lineno,a.end_col_offset or a.col_offset) <= (use.lineno,use.col_offset)]


def _before(bindings, expr, use):
    earlier = _candidates(bindings, expr, use)
    return earlier[0] if len(earlier) == 1 else None


def _call(expr, name=None) -> TypeGuard[ast.Call]:
    return isinstance(expr, ast.Call) and (name is None or isinstance(expr.func, ast.Name) and expr.func.id == name)


def _unwrap(expr):
    return expr.args[0] if (_call(expr, 'list') or _call(expr, 'tuple')) and len(expr.args) == 1 else expr


def _produced(fn):
    assignments = _bindings(fn)
    body = list(ast.walk(fn))
    accumulators = {n.value.id for n in body if isinstance(n, ast.Return) and isinstance(n.value, ast.Name)}
    for n in body:
        if not isinstance(n, ast.Call) or not isinstance(n.func, ast.Attribute) or n.func.attr != 'append':
            continue
        if not isinstance(n.func.value, ast.Name) or n.func.value.id not in accumulators or len(n.args) != 1:
            continue
        field = n.args[0]
        if not isinstance(field, ast.Subscript) or not isinstance(field.slice, ast.Constant) or not isinstance(field.slice.value, int):
            continue
        fields = [_unwrap(r.elts[field.slice.value]) for r in _candidates(assignments, field.value, n)
                  if isinstance(r, ast.Tuple) and 0 <= field.slice.value < len(r.elts)]
        fields = [p for p in fields if not (isinstance(p, ast.Constant) and p.value is None)]
        if len(fields) != 1:
            continue
        packed = fields[0]
        if _call(packed, 'zip'):
            for slot, selector in enumerate(packed.args):
                if not isinstance(selector, ast.Name):
                    continue
                for ref in body:
                    if not isinstance(ref, ast.Subscript) or not ref.lineno < packed.lineno:
                        continue
                    idx = _unwrap(ref.slice)
                    if isinstance(idx, ast.Name) and idx.id == selector.id:
                        view = _before(assignments, ref.value, ref)
                        if isinstance(view, ast.Call) and len(view.args) == 1 and not view.keywords:
                            if isinstance(view.func, (ast.Name, ast.Attribute,)) and isinstance(view.args[0], ast.Call):
                                yield slot, len(packed.args), view, ref.lineno, packed.lineno


def _consumed(fn):
    args = [x.arg for x in fn.args.args]
    assignments = _bindings(fn)
    for loop in ast.walk(fn):
        if not isinstance(loop, ast.For) or not isinstance(loop.target, ast.Tuple) or not _call(loop.iter, 'zip'):
            continue
        for var, stream in zip(loop.target.elts, loop.iter.args):
            if not isinstance(var, ast.Name) or not isinstance(stream, ast.Name) or stream.id not in args:
                continue
            for comp in ast.walk(loop):
                if not isinstance(comp, (ast.ListComp, ast.GeneratorExp)) or len(comp.generators) != 1:
                    continue
                g = comp.generators[0]
                if not isinstance(g.iter, ast.Name) or g.iter.id != var.id or not isinstance(g.target, ast.Tuple):
                    continue
                slots = {t.id: i for i,t in enumerate(g.target.elts) if isinstance(t, ast.Name)}
                for ref in ast.walk(comp.elt):
                    if isinstance(ref, ast.Subscript) and isinstance(ref.slice, ast.Name) and ref.slice.id in slots:
                        yield args.index(stream.id), slots[ref.slice.id], len(g.target.elts), _before(assignments, ref.value, ref), ref.lineno


def discover(source):
    """Return possible witnessed producer/consumer mismatches, never run source.

    Supports direct bindings, zipped positional streams and list comprehensions.
    The AST slice is evidence of possible flow, not a general alias/control analysis.
    """
    tree = ast.parse(source)
    functions = {x.name:x for x in tree.body if isinstance(x, ast.FunctionDef)}
    assignments = _bindings(tree)
    calls = [x for x in ast.walk(tree) if isinstance(x, ast.Call) and isinstance(x.func, ast.Name)]
    out = []
    for fn in functions.values():
        for arg, slot, arity, raw, line in _consumed(fn):
            if not isinstance(raw, ast.Call):
                continue
            for call in calls:
                if not isinstance(call.func, ast.Name) or call.func.id != fn.name or len(call.args) <= arg:
                    continue
                instance = _before(assignments, call.args[arg], call)
                if not isinstance(instance, ast.Call) or not isinstance(instance.func, ast.Name):
                    continue
                origin = functions.get(instance.func.id)
                if origin is None or origin is fn:
                    continue
                for i, n, wrapped, read, pack in _produced(origin):
                    if (i,n) == (slot,arity) and ast.dump(wrapped.args[0]) == ast.dump(raw):
                        found = {'wrapper':ast.unparse(wrapped.func), 'slot':slot, 'arity':arity,
                                 'producer':[read,pack], 'consumer':[line,call.lineno]}
                        if found not in out:
                            out.append(found)
    return out


def alignments(native, view, fields, operations, *, allow_identity=False):
    """Synthesize safe coordinate transports; never invoke functions named by input."""
    import numpy as np
    native, view = map(np.asarray, (native, view))
    if native.ndim != 1 or view.shape != native.shape or len(native) < 2:
        return []
    n = len(native)
    if not (np.isfinite(native).all() and np.isfinite(view).all()):
        return []
    if np.any(np.isclose(np.diff(np.sort(native)), 0., atol=1e-12, rtol=0.)):
        return []
    if operations is None:  # Fixed baseline permits any unique bijection.
        index = {v:i for i,v in enumerate(native)}
        orders = [tuple(index.get(v, -1) for v in view)]
    else:
        orders = []
        for name in operations:
            if name in ('np.sort','numpy.sort','sorted'):
                orders.append(tuple(np.argsort(native, kind='stable')))
            if name in ('np.flip','numpy.flip'):
                orders.append(tuple(range(n-1,-1,-1)))
    good = {p for p in orders if len(set(p)) == n and min(p) >= 0 and np.array_equal(native[list(p)],view)}
    if len(good) != 1:
        return []
    p = list(map(int,next(iter(good))))
    if p == list(range(n)) and not allow_identity:
        return []
    return [{'field':name,'axis':axis,'order':p} for name,field in sorted(fields.items())
            for axis,size in enumerate(np.shape(field)) if size == n]
