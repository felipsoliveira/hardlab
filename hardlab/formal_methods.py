"""Bounded scalar formula extraction from presentation MathML; no source code execution."""
import ast
import math
import operator
import re
from typing import Any
import unicodedata
import xml.etree.ElementTree as ET


_BINARY = {ast.Add: '+', ast.Sub: '-', ast.Mult: '*', ast.Div: '/', ast.Pow: '^'}
_OP = dict(zip(('+', '-', '*', '/', '^'), (operator.add, operator.sub, operator.mul, operator.truediv, operator.pow)))
_FUNC = {'sqrt': math.sqrt, 'exp': math.exp, 'log': math.log, 'sin': math.sin,
         'cos': math.cos, 'tan': math.tan, 'abs': abs}
_SPECIAL = {'π': math.pi}
_SYMBOL = re.compile(r'[^\W\d_]\w{0,31}\Z')


def _valid_name(s):
    return _SYMBOL.fullmatch(s) and '__' not in s


def formula(text):
    """Lower an explicit scalar equation into a bounded, serializable expression tree."""
    if len(text) > 1024 or text.count('=') != 1:
        raise ValueError('not a bounded explicit assignment')
    lhs, rhs = (s.strip() for s in text.split('='))
    if not _valid_name(lhs) or lhs in _SPECIAL or lhs in _FUNC:
        raise ValueError('unsupported left side')
    try:
        root = ast.parse(rhs.replace('^', '**').replace('−', '-'), mode='eval').body
    except (SyntaxError, RecursionError) as e:
        raise ValueError('unsupported syntax') from e
    if sum(1 for _ in ast.walk(root)) > 96:
        raise ValueError('too many nodes')
    inputs = set()

    def lower(n):
        if isinstance(n, ast.Name) and _valid_name(n.id) and n.id not in _FUNC:
            if n.id not in _SPECIAL:
                inputs.add(n.id)
            return ('symbol', n.id)
        if isinstance(n, ast.Constant) and isinstance(n.value, (float, int)) and not isinstance(n.value, bool) and abs(n.value) <= 1e12:
            return ('number', n.value)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            return ('neg', lower(n.operand)) if isinstance(n.op, ast.USub) else lower(n.operand)
        if isinstance(n, ast.BinOp) and type(n.op) in _BINARY:
            if isinstance(n.op, ast.Pow) and not (isinstance(n.right, ast.Constant) and
                    isinstance(n.right.value, (int, float)) and not isinstance(n.right.value, bool) and abs(n.right.value) <= 8):
                raise ValueError('unsupported power')
            return (_BINARY[type(n.op)], lower(n.left), lower(n.right))
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNC
                and len(n.args) == 1 and not n.keywords):
            return (n.func.id, lower(n.args[0]))
        raise ValueError('unsupported expression')

    tree = lower(root)
    if lhs in inputs or not inputs:
        raise ValueError('recursive or constant assignment')
    return dict(output=lhs, inputs=sorted(inputs), tree=tree)


def evaluate(program, values):
    if set(program['inputs']) != set(values) or any(type(v) not in (int, float) or not math.isfinite(v) for v in values.values()):
        raise ValueError('incorrect scalar inputs')

    def solve(t):
        o, a, *b = t
        if o == 'symbol':
            return _SPECIAL[a] if a in _SPECIAL else float(values[a])
        if o == 'number':
            return float(a)
        if o == 'neg':
            return -solve(a)
        if o in _FUNC:
            return _FUNC[o](solve(a))
        return _OP[o](solve(a), solve(b[0]))

    try:
        result = solve(program['tree'])
        if not math.isfinite(result):
            raise ValueError('non-finite result')
        return result
    except (ArithmeticError, TypeError) as e:
        raise ValueError('outside real numeric domain') from e


def _mathml(node):
    tag = node.tag.rsplit('}', 1)[-1]
    text = (node.text or '').strip()
    kids = list(node)
    if tag == 'semantics':
        return _mathml(kids[0])
    if tag in ('math', 'mrow', 'mstyle'):
        result = ''
        for child in kids:
            t = _mathml(child)
            if t == '\u2061':
                if not re.search(r'(?<!\w)(sqrt|exp|log|sin|cos|tan|abs)$', result):
                    raise ValueError('unknown function application')
                continue
            if t and result and (result[-1].isalnum() or result[-1] == ')') and (t[0].isalnum() or t[0] == '('):
                if not (t.startswith('(') and re.search(r'(?<!\w)(sqrt|exp|log|sin|cos|tan|abs)$', result)):
                    result += '*'
            result += t
        return result.rstrip('.,;')
    if tag == 'mi':
        if 'bold' in node.get('mathvariant', '') or any('BOLD' in unicodedata.name(c, '') for c in text):
            raise ValueError('non-scalar notation')
        t = unicodedata.normalize('NFKC', text)
        if _valid_name(t):
            return t
    if tag == 'mn' and re.fullmatch(r'\d+(?:\.\d+)?', text):
        return text
    if tag == 'mo':
        if text in ('=', '-', '+', '/', '(', ')', '.', ',', ';', '\u2061'):
            return text
        if text in ('−', '⋅', '×', '\u2062', '\u200b', ':='):
            return {'−': '-', '⋅': '*', '×': '*', '\u2062': '*', '\u200b': '', ':=': '='}[text]
    if (tag == 'msub' and len(kids) == 2) or (tag == 'msubsup' and len(kids) == 3):
        x, y = (unicodedata.normalize('NFKC', (c.text or '').strip())
                if c.tag.rsplit('}', 1)[-1] == 'mtext' and not len(c) else _mathml(c) for c in kids[:2])
        if _valid_name(x) and re.fullmatch(r'\w+', y):
            label = x+'_'+y
            if len(kids) == 2:
                return label
            if kids[2].tag.rsplit('}', 1)[-1] == 'mn':
                return f'({label})**{_mathml(kids[2])}'
    if tag == 'mfrac' and len(kids) == 2:
        x, y = map(_mathml, kids)
        return f'(({x})/({y}))'
    if tag == 'msup' and len(kids) == 2 and kids[1].tag.rsplit('}', 1)[-1] == 'mn':
        x, y = map(_mathml, kids)
        return f'({x})**{y}'
    if tag == 'msqrt':
        return 'sqrt('+_mathml(kids[0])+')' if len(kids) == 1 else _mathml(ET.Element('unsupported'))
    raise ValueError('unsupported MathML: '+tag)


def extract(html):
    if len(html) > 8_000_000:
        raise ValueError('source too large')
    rows = []
    for m in re.finditer(r'<math\b([^>]*)>.*?</math>', html, re.S):
        if not re.search(r'\bdisplay=[\'"]block[\'"]', m[1]):
            continue
        row: dict[str, Any] = dict(anchor=None, offset=m.start())
        try:
            if len(m[0]) > 64_000:
                raise ValueError('formula markup too large')
            node = ET.fromstring(m[0])
            row.update(anchor=node.get('id'), tex=node.get('alttext'))
            row['formula'] = formula(_mathml(node))
        except (ValueError, ET.ParseError, IndexError, RecursionError) as e:
            row['abstain'] = str(e)
        rows.append(row)
    return rows
