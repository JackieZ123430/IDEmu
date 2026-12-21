"""CAN simulado -> HMI do iDrive 7 (tela central), pelo FIFO do idemu-fakesvc.

O HU_HMI recebe os dados do carro por serviços SOME/IP; o `idemu-fakesvc` (src/mgu/fakesvc.c) oferece esses serviços no guest e aceita, em /run/fakesvc.ctl,
linhas `set <campo> <hex>` que trocam o valor do campo e avisam os assinantes. Aqui os sinais do CanBus (os mesmos da aba CAN e do cluster virtual) viram o
valor serializado de cada campo (CommonAPI SOME/IP: big endian, structs sem campo de tamanho, enum de 1 byte) e são enviados quando mudam.

Os layouts abaixo (nome do campo, membros, largura) vêm da descrição das interfaces do próprio guest (someip-interfaces.json); as escalas dos valores são as
mais prováveis e ainda não foram conferidas na tela do HMI (veja docs/OUTRAS_GERACOES.md).

O que aparece na tela é o Check Control: `ccList` (KombiInterface_2) leva a lista de avisos ativos, que o IDEmu calcula dos mesmos sinais (porta aberta,
combustível baixo...), como o cluster faria. O HMI mostra o contador no cabeçalho e os textos em CAR > Vehicle status > Check Control.
"""
import struct
import threading
import time

# (campo, [(membro, largura em bytes, função dos sinais -> inteiro)]); a ordem dos membros é a do struct
def _i(v): return int(round(v))
def _clamp(v, lo, hi): return max(lo, min(hi, v))

FIELDS = [
    ('statusCarSpeed2', [('speedVehicleCentreOfGravity', 2, lambda s: _clamp(_i(s['vehicle_speed'] * 100), 0, 0xFFFD))]),
    ('statusEngineSpeed2', [('actualValueRPMEngineCrankshaft', 2, lambda s: _clamp(_i(s['engine_rpm']), 0, 0xFFFD))]),
    ('statusEngineTemperature', [('temperatureEngineDrive', 1, lambda s: _clamp(_i(s['coolant_temp'] + 48), 0, 254)),
                                 ('temperatureEngineOilDrive', 1, lambda s: _clamp(_i(s['coolant_temp'] + 48), 0, 254))]),
    ('statusHandBrake', [('statusContactHandBrake', 1, lambda s: 2 if s['parking_brake'] else 1)]),
    ('statusBeltContacts2', [('statusBeltBuckleSwitchDR', 1, lambda s: 1 if s['seatbelt_driver'] else 0),
                             ('statusBeltBuckleSwitchPS', 1, lambda s: 1 if s['seatbelt_passenger'] else 0),
                             ('statusBeltBuckleSwitchRLH', 1, lambda s: 2),
                             ('statusBeltBuckleSwitchRM', 1, lambda s: 2),
                             ('statusBeltBuckleSwitchRRH', 1, lambda s: 2)]),
    ('statusTyrePressure', [('actualValuePressureTyreFLH', 2, lambda s: _i(s['tire_pressure_fl'] * 100)),
                            ('actualValuePressureTyreFRH', 2, lambda s: _i(s['tire_pressure_fr'] * 100)),
                            ('actualValuePressureTyreRLH', 2, lambda s: _i(s['tire_pressure_rl'] * 100)),
                            ('actualValuePressureTyreRRH', 2, lambda s: _i(s['tire_pressure_rr'] * 100))]),
    ('statusRangeTankStatus', [('fluidLevelFuelTank', 1, lambda s: _clamp(_i(s['fuel_level']), 0, 254)),
                               ('fluidLevelFuelTankLeftHand', 1, lambda s: 0), ('fluidLevelFuelTankRightHand', 1, lambda s: 0),
                               ('statusFluidLevelFuelTankSpare', 1, lambda s: 0),
                               ('range', 2, lambda s: _clamp(_i(s['fuel_level'] / max(s['fuel_consumption'], 4.0) * 100), 0, 0xFFFD)),
                               ('mileageKilometre', 4, lambda s: _clamp(_i(s['odometer']), 0, 0xFFFFFFFD))]),
]


def pack(members, sig):
    """Hex do struct (big endian) com os valores calculados a partir de `sig` ({sinal: valor})."""
    out = bytearray()
    for _, width, fn in members:
        out += (int(fn(sig)) & ((1 << (8 * width)) - 1)).to_bytes(width, 'big')
    return out.hex()


def control_lines(sig, last=None, lang='en'):
    """Linhas `set <campo> <hex>` dos campos cujo valor mudou desde `last` (dict campo -> hex, atualizado aqui)."""
    lines = []
    for name, h in [(n, pack(m, sig)) for n, m in FIELDS] + [('ccList', cc_list(sig, lang))]:
        if last is not None:
            if last.get(name) == h: continue
            last[name] = h
        lines.append('set %s %s' % (name, h))
    return lines


# ---- Check Control: (id, cor, condição, textos). A ordem é a prioridade: o que não couber no quadro fica de fora.
RED, YELLOW = 1, 2
CC_MAX = 94               # bytes do valor: o fakesvc guarda até 96 (MAXV) e a linha do FIFO tem de ficar com até 200 caracteres
_DOORS = ('door_driver', 'door_passenger', 'door_rear_driver', 'door_rear_passenger')
_TYRES = ('tire_pressure_fl', 'tire_pressure_fr', 'tire_pressure_rl', 'tire_pressure_rr')
CC = [
    (101, RED, lambda s: s['coolant_temp'] >= 120, {'en': 'Engine too hot', 'pt': 'Motor muito quente', 'de': 'Motor zu heiß'}),
    (102, RED, lambda s: s['parking_brake'] and s['vehicle_speed'] > 5, {'en': 'Release parking brake', 'pt': 'Solte o freio de mão', 'de': 'Parkbremse lösen'}),
    (103, YELLOW, lambda s: any(s[d] for d in _DOORS), {'en': 'Door open', 'pt': 'Porta aberta', 'de': 'Tür offen'}),
    (104, YELLOW, lambda s: s['hood_open'], {'en': 'Bonnet open', 'pt': 'Capô aberto', 'de': 'Motorhaube offen'}),
    (105, YELLOW, lambda s: s['trunk_open'], {'en': 'Boot open', 'pt': 'Mala aberta', 'de': 'Heck offen'}),
    (106, YELLOW, lambda s: any(s[t] < 1.8 for t in _TYRES), {'en': 'Tyre low', 'pt': 'Pneu baixo', 'de': 'Reifendruck'}),
    (107, YELLOW, lambda s: s['fuel_level'] < 8, {'en': 'Fuel low', 'pt': 'Tanque baixo', 'de': 'Tank leer'}),
]
CC_SIGNALS = _DOORS + ('hood_open', 'trunk_open')


SIGNALS = ('vehicle_speed', 'engine_rpm', 'coolant_temp', 'parking_brake', 'seatbelt_driver', 'seatbelt_passenger', 'tire_pressure_fl', 'tire_pressure_fr',
           'tire_pressure_rl', 'tire_pressure_rr', 'fuel_level', 'fuel_consumption', 'odometer') + CC_SIGNALS


def _utf16(t):            # string do CommonAPI: tamanho u32, BOM, UTF-16BE, terminador
    b = b'\xfe\xff' + t.encode('utf-16-be') + b'\0\0'
    return struct.pack('>I', len(b)) + b


def cc_list(sig, lang='en'):
    """Hex do campo ccList: array de CCListElementUnion (tamanho u32, tipo u32 = 1, struct) com os avisos ativos, até CC_MAX bytes."""
    out = b''
    for ident, color, active, texts in CC:
        if not active(sig): continue
        st = struct.pack('>H', ident) + _utf16(texts.get(lang[:2], texts['en'])) + struct.pack('>HBBI', 1, color, 0, 0)      # símbolo, cor, recuo, recurso
        item = struct.pack('>II', len(st), 1) + st
        if 4 + len(out) + len(item) <= CC_MAX: out += item
    return (struct.pack('>I', len(out)) + out).hex()


def signals_of(can):
    return {n: can.get_signal(n) for n in SIGNALS}


class Car7Feeder(object):
    """Thread do runtime do iDrive 7: a cada `period` s manda ao FIFO do fakesvc o que mudou no CAN simulado."""
    CC_REPEAT = 15.0          # s: o HMI descarta a lista que chega enquanto ele ainda inicia; com aviso ativo ela é reenviada
    CC_AFTER, CC_TIMES = 2.0, 2   # ele também ignora o 1º envio da lista vazia (medido): toda mudança é repetida CC_TIMES vezes, a cada CC_AFTER s
    def __init__(self, rt, period=1.0):
        self.rt = rt; self.period = period; self.last = {}; self._cc_t = 0.0; self._cc_left = 0; self.sent = 0; self._stop = threading.Event(); self._t = None

    def start(self):
        self._t = threading.Thread(target=self._loop, daemon=True); self._t.start()

    def stop(self): self._stop.set()

    def send(self):
        can = self.rt.can
        if can is None or self.rt.state != 'running' or getattr(self.rt, 'role', 'hu') != 'hu': return 0
        now = time.time()
        old = self.last.get('ccList'); age = now - self._cc_t
        again = old is not None and (self._cc_left > 0 and age >= self.CC_AFTER or old != '00000000' and age >= self.CC_REPEAT)
        if again: self.last.pop('ccList')
        lines = control_lines(signals_of(can), self.last, (getattr(self.rt, 'env', None) or {}).get('language') or 'en')
        if any(l.startswith('set ccList ') for l in lines):
            self._cc_t = now; self._cc_left = max(0, self._cc_left - 1) if self.last.get('ccList') == old else self.CC_TIMES
        if lines:
            # um printf só; 1<> abre o FIFO sem esperar um leitor (com > o shell do guest trava se o fakesvc não existir)
            self.rt.guest("printf '%s\\n' 1<>/run/fakesvc.ctl" % '\\n'.join(lines))
            self.sent += len(lines)
        return len(lines)

    def reset(self): self.last.clear()          # reinício do guest: o fakesvc volta aos valores padrão

    def _loop(self):
        while not self._stop.wait(self.period):
            try: self.send()
            except Exception: pass
