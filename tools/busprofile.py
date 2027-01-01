#!/usr/bin/env python3
"""busprofile.py: resume um log de CAN em formato candump (`(ts) can0 1A0#0011...`) por ID: quantas vezes, período, DLC e quais bytes variam.

Serve para o que a issue #24 pediu: ver "o que um módulo manda e espera no barramento". Grave o barramento com o módulo presente (ex.: o CIC, o CID, o CAS) e rode:

    python3 tools/busprofile.py captura.log                 # tabela por ID
    python3 tools/busprofile.py captura.log --diag          # só o tráfego de diagnóstico (UDS/ISO-TP) e os endereços que respondem
    python3 tools/busprofile.py com.log --diff sem.log      # IDs que existem em com.log e sumiram em sem.log (o que o módulo ausente deixou de mandar)

Só mostra o que está no log: não inventa o significado dos bytes. Formato do endereço de diagnóstico BMW (publico): testador 0x6F1 -> ECU 0x600+endereço (byte 0 =
endereço da ECU), a ECU responde em 0x600+endereço com byte 0 = 0xF1. Só biblioteca padrão."""
import argparse, collections, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from idemu.canbus import parse_candump_line, fmt_id


def load(path):
    """{id: {'n', 'ts' [lista], 'dlc' {dlc: n}, 'min'/'max' [por byte], 'last'}}"""
    out = {}
    with open(path, errors='replace') as f:
        for line in f:
            r = parse_candump_line(line)
            if not r: continue
            ts, cid, data, ext = r
            e = out.setdefault((cid, ext), {'n': 0, 'ts': [], 'dlc': collections.Counter(), 'min': [255] * 8, 'max': [0] * 8, 'last': b'', 'b0': set()})
            e['n'] += 1; e['ts'].append(ts); e['dlc'][len(data)] += 1; e['last'] = data
            if data: e['b0'].add(data[0])
            for i, b in enumerate(data):
                if b < e['min'][i]: e['min'][i] = b
                if b > e['max'][i]: e['max'][i] = b
    return out


def period_ms(ts):
    if len(ts) < 3: return None
    d = sorted(b - a for a, b in zip(ts, ts[1:]))
    return 1000.0 * d[len(d) // 2]       # mediana: aguenta uma lacuna na captura


def row(key, e):
    cid, ext = key; p = period_ms(e['ts'])
    var = ''.join('V' if e['min'][i] != e['max'][i] else 'c' for i in range(max(e['dlc'] or [0])))      # V = o byte varia, c = constante
    return '%s  n=%-6d periodo=%-8s dlc=%-4s bytes=%-8s ultimo=%s' % (fmt_id(cid, ext), e['n'], ('%.0f ms' % p) if p else '-', '/'.join(str(k) for k in sorted(e['dlc'])), var, e['last'].hex())


def diag(prof):
    """Pares testador/ECU no esquema 0x6F1 -> 0x6xx (endereçamento estendido: o byte 0 é o endereço do outro lado)."""
    res = []
    for (cid, ext), e in sorted(prof.items()):
        if ext or not 0x600 <= cid <= 0x6FF: continue
        res.append('%s  n=%d  ultimo=%s  (%s)' % (fmt_id(cid), e['n'], e['last'].hex(),
                   'testador -> ECUs ' + ' '.join('0x%02X' % b for b in sorted(e['b0'])) if cid == 0x6F1 else 'resposta da ECU 0x%02X' % (cid - 0x600)))
    asked = prof.get((0x6F1, False), {'b0': ()})['b0']
    mute = [b for b in sorted(asked) if (0x600 + b, False) not in prof and b < 0xF0 and b not in (0xDF, 0xEF)]      # endereços funcionais (todas as ECUs) não são uma ECU muda
    if mute: res.append('chamadas sem resposta: ' + ' '.join('0x%02X' % b for b in mute))
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0]); ap.add_argument('log'); ap.add_argument('--diff', metavar='OUTRO_LOG'); ap.add_argument('--diag', action='store_true')
    a = ap.parse_args(argv); prof = load(a.log)
    if a.diag:
        print('\n'.join(diag(prof)) or '(nenhum quadro 0x600-0x6FF)'); return 0
    if a.diff:
        other = load(a.diff); gone = sorted(set(prof) - set(other))
        print('IDs em %s e ausentes em %s: %d' % (os.path.basename(a.log), os.path.basename(a.diff), len(gone)))
        for k in gone: print(row(k, prof[k]))
        return 0
    for k in sorted(prof): print(row(k, prof[k]))
    return 0


if __name__ == '__main__': sys.exit(main())
