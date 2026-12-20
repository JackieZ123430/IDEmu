"""IOC emulado do iDrive 8 (MGU22), servido na segunda porta serial do QEMU.

No carro o SoC fala com o IOC (o microcontrolador de energia) por uma serial; o `inc-srv` do guest
fala HDLC com ele e o `ioc-abstraction` publica o estado (ciclo de vida, rede, ambiente...) para o
NodeStateManager. Sem IOC o NSM nunca vê um estado de energia válido e desliga o nó uns 3 minutos
depois do boot (ver docs/IDRIVE8-MEDIAONOFF.md, "Sixth/Seventh round").

Este módulo é só o motor: enlace HDLC (flags 0x7e, escape 0x7d, endereço 1, CRC-16/X25, números de
sequência módulo 8) e uma camada de mensagens dirigida por um *perfil*. O perfil traz as constantes do
protocolo (identificadores de serviço/função e o valor do estado de energia). Ele é lido do firmware
do próprio usuário (mgu22/ioc.json, fora do repositório) e nunca é commitado: veja
tools/mgu/ioc_profile.example.json para o formato e docs/IDRIVE8-MEDIAONOFF.md para o significado.

Política das mensagens (todas curtas, sobre o payload de cada quadro de informação):
  * `handshake.match` (prefixo hex): o inc-srv abre a conversa; respondemos `handshake.reply`.
  * qualquer outra mensagem de `read_len` bytes é um pedido de leitura de atributo: a resposta é o
    próprio pedido seguido de `value_len` bytes (zeros), a não ser que `overrides` traga o valor.
  * demais mensagens só são confirmadas no enlace.
"""
import json, os, threading, time

FLAG, ESC = 0x7e, 0x7d
ESC_XOR = 0x10          # observado no inc-srv: o byte escapado sai com o bit 4 invertido (o HDLC clássico usaria 0x20)


def crc16(data):
    c = 0xffff
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0x8408 if c & 1 else c >> 1
    return c ^ 0xffff


def encode(frame):
    """Quadro (endereço, controle, dados) -> bytes na linha: FCS (byte baixo primeiro), escape e flags."""
    c = crc16(frame)
    raw = bytes(frame) + bytes((c & 255, c >> 8))
    out = bytearray([FLAG])
    for b in raw:
        if b in (FLAG, ESC):
            out += bytes((ESC, b ^ ESC_XOR))
        else:
            out.append(b)
    out.append(FLAG)
    return bytes(out)


class Deframer:
    def __init__(self):
        self.buf = bytearray(); self.esc = False

    def feed(self, data):
        """Devolve os quadros completos (sem FCS) que o fluxo `data` fechou; quadros com FCS errado são descartados."""
        out = []
        for b in data:
            if b == FLAG:
                f, self.buf, self.esc = bytes(self.buf), bytearray(), False
                if len(f) >= 4 and crc16(f[:-2]) == f[-2] | f[-1] << 8:
                    out.append(f[:-2])
                continue
            if b == ESC:
                self.esc = True; continue
            if self.esc:
                b ^= ESC_XOR; self.esc = False
            if len(self.buf) < 1024:
                self.buf.append(b)
        return out


def load_profile(path):
    """Lê o perfil (JSON); levanta OSError/ValueError se não existir ou estiver errado."""
    with open(path) as f:
        p = json.load(f)
    h = p['handshake']
    prof = {'hs_match': bytes.fromhex(h['match']), 'hs_reply': bytes.fromhex(h['reply']),
            'read_len': int(p.get('read_len', 3)), 'value_len': int(p.get('value_len', 8)),
            'overrides': {bytes.fromhex(o['match']): bytes.fromhex(o['value']) for o in p.get('overrides', [])}}
    return prof


class Link:
    """Lado IOC do enlace HDLC: confirma, numera e entrega as mensagens ao `handler`."""

    def __init__(self, profile, send):
        self.p = profile; self.send = send; self.vs = 0; self.vr = 0; self.addr = 1
        self.connected = False; self.trace = None

    def _i(self, payload):
        if self.trace: self.trace('-> I ctl=%02x ' % ((self.vs << 1) | (self.vr << 5)) + payload.hex(' '))
        self.send(encode(bytes((self.addr, (self.vs << 1) | (self.vr << 5))) + payload))
        self.vs = (self.vs + 1) & 7

    def _s(self):
        if self.trace: self.trace('-> RR nr=%d' % self.vr)
        self.send(encode(bytes((self.addr, 0x01 | (self.vr << 5)))))

    def message(self, m):
        """Resposta (ou None) a uma mensagem do inc-srv."""
        p = self.p
        if m.startswith(p['hs_match']):
            return p['hs_reply']
        if len(m) == p['read_len']:
            return m + p['overrides'].get(m, bytes(p['value_len']))
        return None

    def frame(self, f):
        if len(f) < 2:
            return
        if self.trace: self.trace('<- ' + f.hex(' '))
        self.addr, ct = f[0], f[1]
        if ct & 0xef == 0x2f:                       # SABM: reinicia a numeração e aceita o enlace
            self.vs = self.vr = 0; self.connected = True
            self.send(encode(bytes((self.addr, 0x73 if ct & 0x10 else 0x63))))
        elif ct & 0xef == 0x43:                     # DISC
            self.connected = False
            self.send(encode(bytes((self.addr, 0x73 if ct & 0x10 else 0x63))))
        elif not ct & 1:                            # quadro de informação
            if (ct >> 1) & 7 != self.vr:            # fora de ordem: repete a confirmação atual
                self._s(); return
            self.vr = (self.vr + 1) & 7
            r = self.message(f[2:])
            if r is not None:
                self._i(r)
            else:
                self._s()


class IocEmu:
    """Liga o `Link` ao socket do chardev da segunda serial do QEMU, numa thread própria."""

    def __init__(self, connect, profile, stop_ev, log=None):
        self.connect = connect; self.profile = profile; self.stop_ev = stop_ev; self.log = log or (lambda m: None)
        self.sock = None; self.t = threading.Thread(target=self._run, daemon=True, name='ioc-emu')

    def start(self):
        self.t.start(); return self

    def close(self):
        s, self.sock = self.sock, None
        if s is not None:
            try: s.close()
            except OSError: pass

    def _run(self):
        while not self.stop_ev.is_set():
            try:
                s = self.connect()
            except Exception:
                time.sleep(0.5); continue
            self.sock = s; df = Deframer(); link = Link(self.profile, lambda b: s.sendall(b))
            if os.environ.get('IDEMU_IOC_TRACE'): link.trace = lambda m, f=open(os.environ['IDEMU_IOC_TRACE'], 'a'): (f.write(m + '\n'), f.flush())
            self.log('IOC emulado ligado')
            try:
                while not self.stop_ev.is_set():
                    d = s.recv(4096)
                    if not d:
                        break
                    if link.trace: link.trace('raw ' + d.hex(' '))
                    for f in df.feed(d):
                        link.frame(f)
            except OSError:
                pass
            finally:
                self.close()
            time.sleep(0.5)
