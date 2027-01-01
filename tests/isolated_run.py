"""Pasta de execução própria para os testes que criam um runtime: a padrão (/tmp/idemu-<uid>) é a dos emuladores abertos e de outras suítes rodando ao mesmo tempo.

Uso no módulo de teste:  from isolated_run import setUpModule, tearDownModule"""
import shutil
import tempfile
from unittest import mock

from idemu import ipc

_active = []


def setUpModule():
    d = tempfile.mkdtemp(prefix='idemu-run')
    p = mock.patch.object(ipc, 'run_root', lambda: d)
    p.start()
    _active.append((p, d))


def tearDownModule():
    p, d = _active.pop()
    p.stop()
    shutil.rmtree(d, ignore_errors=True)
