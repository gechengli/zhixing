import json, sys, os
import io
import tokenize
from functools import lru_cache
from pathlib import Path
vendor = Path(__file__).resolve().parent / 'semantic_vendor'
sys.path.insert(0, str(vendor))
import jedi
from jedi.api.environment import InterpreterEnvironment
from jedi.inference import sys_path
from jedi.inference.compiled.subprocess import functions
from jedi.api import completion

jedi.settings.auto_import_modules = []
jedi.settings.use_filesystem_cache = False
completion.complete_file_name = lambda *a, **k: ()
sys_path.check_sys_path_modifications = lambda *a, **k: ()
_lookup = functions.get_module_info
def lookup(state, sys_path=None, full_name=None, **kw):
    if full_name in ('builtins','sys'):
        return _lookup(state, [], full_name, **kw)
    return None, None
functions.get_module_info = lookup
functions.iter_module_names = lambda *a, **k: []
_load = functions.load_module
def load_builtin(state, **kwargs):
    if kwargs.get("dotted_name") not in ("sys", "builtins"):
        return None
    return _load(state, **kwargs)
functions.load_module = load_builtin
project = jedi.Project(os.getcwd(), sys_path=[], smart_sys_path=False,
                      load_unsafe_extensions=False)
env = InterpreterEnvironment()
doc = Path.cwd() / 'editor.py'

def units(s):
    return len(s.encode('utf-16-le')) // 2

@lru_cache(maxsize=1)
def in_text(code,pos):
    # Tokenize Python text directly, without interpreting encoding cookies.
    try:
        for t in tokenize.generate_tokens(io.StringIO(code).readline):
            if t.start >= pos:
                break
            if t.type == tokenize.COMMENT and t.end >= pos:
                return True
            if t.type == tokenize.STRING and t.end > pos:
                return True
            if t.type == getattr(tokenize,'FSTRING_MIDDLE',-1) and t.end >= pos:
                return True
            if t.type == tokenize.ERRORTOKEN and t.string in ("'",'"') and t.start[0]==pos[0]:
                return True
    except tokenize.TokenError as exc:
        return 'string' in exc.args[0] and exc.args[1] < pos
    except (IndentationError,SyntaxError):
        pass
    return False

@lru_cache(maxsize=1)
def document(code):
    return jedi.Script(code=code, path=doc, project=project, environment=env)

def run(op, code, line, column):
    lines = code.split('\n')
    row = lines[line]
    col = len(row.encode('utf-16-le')[:column*2].decode('utf-16-le'))
    pos = line+1, col
    if op in ('complete','signature') and in_text(code,pos):
        return dict(suppressed=True)
    script = document(code)
    def span(i, a, b):
        def point(n):
            return dict(line=i, character=units(lines[i][:n]))
        return dict(start=point(a), end=point(b))
    if op == 'complete':
        end = col
        while end < len(row) and ('a'+row[end]).isidentifier():
            end += 1
        items = []
        fallback_start = None
        try:
            candidates = script.complete(*pos)
        except RecursionError:
            # Jedi can recurse on a partially typed member of an inferred generic.
            # Requery the same receiver before the member prefix, then filter real candidates.
            start = col
            while start and ('a'+row[start-1]).isidentifier():
                start -= 1
            if start <= 0 or row[start-1] != '.' or start == col:
                return dict(items=[])
            prefix = row[start:col]
            cleaned = lines.copy()
            cleaned[line] = row[:start]+row[end:]
            short = jedi.Script(code='\n'.join(cleaned), path=doc, project=project, environment=env)
            candidates = [c for c in short.complete(line+1,start) if c.name.casefold().startswith(prefix.casefold())]
            fallback_start = start
        # Jedi may reuse the previous function's scope at the first dedented name.
        if (row[:col].isidentifier() and script.get_context(*pos).type == 'module'):
            candidates = [c for c in candidates if c.module_path != doc or
                          getattr(c.parent(), 'type', None) not in ('function', 'class')]
        # Rank local names before imported/builtin names.
        candidates.sort(key=lambda c: (c.name.startswith('_'), c.module_path != doc))
        for c in candidates[:100]:
            detail = c.description
            if c.type in ('function','class') and len(items)<48:
                try:
                    sigs = c.get_signatures()
                    if sigs:
                        detail = sigs[0].to_string()
                except Exception:
                    pass
            items.append(dict(label=c.name, insertText=c.name, kind=c.type,
                              detail=detail[:500], range=span(line,fallback_start if fallback_start is not None else col-c.get_completion_prefix_length(),end)))
        return dict(items=items)
    if op == 'signature':
        sigs = script.get_signatures(*pos)
        return dict(signature=dict(label=sigs[0].to_string(), activeParameter=sigs[0].index or 0) if sigs else None)
    if op == 'definition':
        for d in script.goto(*pos):
            if d.module_path == doc and d.line:
                return dict(definition=span(d.line-1,d.column,d.column+len(d.name)))
        return dict(definition=None)
    for d in script.infer(*pos):
        return dict(hover=dict(contents=(d.description+'\n'+d.docstring())[:1500].strip()))
    return dict(hover=None)

for request in sys.stdin.buffer:
    try:
        result = dict(ok=True, **run(**json.loads(request)))
        print(json.dumps(result), flush=True)
    except Exception:
        print('{"ok":false}', flush=True)
