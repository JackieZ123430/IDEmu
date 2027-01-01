#!/usr/bin/env python3
"""Gera mgu22/audio.tab, a tabela do gerenciador de áudio emulado do iDrive 8 (src/mgu22/idemuam.c), a partir da imagem do usuário.

As fontes e as saídas internas vêm da configuração de roteamento do próprio mediaapp; o resultado é derivado do firmware e fica fora do git (mgu22/).
Uso: gen_audio.py [base.cpio] [saida] [--fonte PEDIDA=REAL]...
  --fonte  o HMI pede a fonte USB por um número e o mediaapp a anuncia por outro. O pedido aparece no log DLT do HMI ("Source not yet registered.
           Delaying connect: [CSourceID=N]") e a real no log do idemuam (/tmp/d_idemuam.log: "fonte N disponibilidade 1" ao espetar o pen drive)."""
import mmap, os, re, sys
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONF = 'mediaconfig/mediaapp_config_hu.xml'


def cpio_file(path, suffix):
    """Conteúdo do primeiro arquivo regular do cpio (newc) cujo nome termina em suffix."""
    with open(path, 'rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        pos = 0
        while m[pos:pos + 6] == b'070701':
            h = m[pos:pos + 110]; size = int(h[54:62], 16); nlen = int(h[94:102], 16); mode = int(h[14:22], 16)
            name = m[pos + 110:pos + 109 + nlen].decode(); data = (pos + 113 + nlen) // 4 * 4
            if name.endswith(suffix) and mode & 0o170000 == 0o100000 and size: return m[data:data + size]
            pos = (data + size + 3) // 4 * 4
            while name == 'TRAILER!!!' and m[pos:pos + 4] == b'\0\0\0\0': pos += 4   # a imagem é mais de um cpio em sequência
    raise SystemExit(f'{suffix} não está em {path}')


def state_property(xml, name):
    """Número da propriedade de som que liga a saída (SP_SINK_STATE): o XML só dá os números, na ordem dos nomes do comentário ao lado."""
    m = re.search(rb'<sink name="' + re.escape(name.encode()) + rb'">.*?</sink>', xml, re.S)
    p = m and re.search(rb'<sound_properties>([\d,\s]+)</sound_properties>\s*<!--(.*?)-->', m.group(0), re.S)
    return dict(zip([x.strip() for x in p.group(2).split(b',')], p.group(1).split(b','))).get(b'SP_SINK_STATE', b'0').decode().strip() if p else '0'


def table(xml, aliases=()):
    """Linhas da tabela: S = fonte (id, domínio, classe, formatos, nome), D = saída interna de um domínio (id, domínio, formatos, propriedade de estado),
    A = número com que o HMI pede uma fonte."""
    routing = ET.fromstring(re.sub(rb'<!--.*?-->', b'', xml, flags=re.S)).find('.//routing'); out = []
    def fmts(e, tag='connection_formats'): return (e.findtext(tag) or '').replace(' ', '') or '-'
    for s in routing.iterfind('sourcelist/source'):
        out.append(f"S {s.findtext('id').strip()} {s.findtext('domain_id').strip()} 1 {fmts(s)} {s.get('name')}")
    for g in routing.iterfind('gatewaylist/gateway'):
        out.append(f"S {g.findtext('src_id').strip()} {g.findtext('src_domain_id').strip()} 1 {fmts(g, 'src_connection_formats')} {g.get('name')}")
    for k in routing.iterfind('sinklist/sink'):
        out.append(f"D {k.findtext('id').strip()} {k.findtext('domain_id').strip()} {fmts(k)} {state_property(xml, k.get('name'))} {k.get('name')}")
    for a, b in aliases: out.append(f'A {a} {b} Alias{b}')
    return '\n'.join(out) + '\n'


def main(argv):
    aliases = []
    while '--fonte' in argv: i = argv.index('--fonte'); aliases.append(argv[i + 1].split('=')); del argv[i:i + 2]
    cpio = argv[0] if argv else os.path.join(ROOT, 'mgu22/base.cpio'); out = argv[1] if len(argv) > 1 else os.path.join(ROOT, 'mgu22/audio.tab')
    t = table(cpio_file(cpio, CONF), aliases)
    with open(out, 'w', encoding='utf-8') as f: f.write(t)
    print(f'{out}: {t.count(chr(10))} linhas')


if __name__ == '__main__': main(sys.argv[1:])
