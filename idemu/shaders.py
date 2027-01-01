"""Shaders do iDrive 5/6 traduzidos do firmware do próprio usuário.

O HMI usa shaders já compilados para a GPU do carro (PowerVR SGX, arquivos .shd). O glhost precisa deles em GLSL: aqui cada .shd dos pacotes `hmi` e `brand`
do ambiente vira `<ambiente>/glsl/<fnv1a>.vert|frag`, e `<ambiente>/glsl/index.txt` liga o hash ao nome do arquivo. Sem isso o glhost adivinha o shader pelo nome e as
cores saem erradas. O resultado deriva do firmware: fica na pasta do ambiente e nunca é distribuído."""
import os, shutil, tempfile
from . import swfl
from .usc import decomp

VERSION = '1'                    # mude quando o tradutor mudar: os ambientes geram de novo
MARK = '/data/ro/'


def paths(env_dir):
    d = os.path.join(env_dir, 'glsl')
    return d, os.path.join(d, 'index.txt')


def ready(env_dir):
    try:
        with open(os.path.join(env_dir, 'glsl', 'done')) as f: return f.read().strip() == VERSION
    except OSError: return False


def sources(env):
    sw = env.get('swfl') or {}
    return [sw[r] for r in ('hmi', 'brand') if sw.get(r) and os.path.isfile(sw[r])]


def generate(env, env_dir, log=print, progress=lambda f: None):
    """Gera a pasta glsl do ambiente. Devolve (traduzidos, total), ou None se os pacotes SWFL não estiverem no lugar."""
    src = sources(env)
    if not src: return None
    work = tempfile.mkdtemp(prefix='glsl-', dir=env_dir); out = os.path.join(work, 'glsl'); os.makedirs(out)
    try:
        for i, p in enumerate(src):
            swfl.extract(p, os.path.join(work, 'shd'), lambda tp, n, m: n.endswith('.shd'), progress=lambda f, i=i: progress(.3 * (i + f) / len(src)))
        files = [os.path.join(r, f) for r, _, ff in os.walk(os.path.join(work, 'shd')) for f in ff]
        names, ok, bad = {}, 0, 0
        for k, p in enumerate(sorted(files)):
            with open(p, 'rb') as f: b = f.read()
            h = decomp.fnv1a(b)
            if k % 50 == 0: progress(.3 + .7 * k / max(1, len(files)))
            if h in names: continue
            rel = p.replace(os.sep, '/'); names[h] = rel.split(MARK, 1)[1] if MARK in rel else os.path.basename(p)
            try: text, g, _ = decomp.decompile(b)
            except Exception: bad += 1; continue                       # o glhost usa o gerador por nome para este
            with open(os.path.join(out, '%08x.%s' % (h, 'vert' if g.vs else 'frag')), 'w') as f: f.write(text)
            ok += 1
        with open(os.path.join(out, 'index.txt'), 'w') as f: f.writelines('%08x %s\n' % kv for kv in names.items())
        with open(os.path.join(out, 'done'), 'w') as f: f.write(VERSION)
        dst = paths(env_dir)[0]; shutil.rmtree(dst, ignore_errors=True); os.replace(out, dst)
        log('shaders do firmware: %d de %d traduzidos' % (ok, len(names))); return ok, len(names)
    finally: shutil.rmtree(work, ignore_errors=True)
