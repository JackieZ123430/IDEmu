"""CAN simulado -> HMI do iDrive 7 (tela central), pelo FIFO do idemu-fakesvc.

O HU_HMI recebe os dados do carro por serviços SOME/IP; o `idemu-fakesvc` (src/mgu/fakesvc.c) oferece esses serviços no guest e aceita, em /run/fakesvc.ctl,
linhas `set <campo> <hex>` que trocam o valor do campo e avisam os assinantes. Aqui os sinais do CanBus (os mesmos da aba CAN e do cluster virtual) viram o
valor serializado de cada campo (CommonAPI SOME/IP: big endian, structs sem campo de tamanho, enum de 1 byte) e são enviados quando mudam.

Os layouts abaixo (nome do campo, membros, largura) vêm da descrição das interfaces do próprio guest (someip-interfaces.json); as escalas dos valores são as
mais prováveis e ainda não foram conferidas na tela do HMI (veja docs/OUTRAS_GERACOES.md).
"""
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
SIGNALS = ('vehicle_speed', 'engine_rpm', 'coolant_temp', 'parking_brake', 'seatbelt_driver', 'seatbelt_passenger', 'tire_pressure_fl', 'tire_pressure_fr',
           'tire_pressure_rl', 'tire_pressure_rr', 'fuel_level', 'fuel_consumption', 'odometer')


def pack(members, sig):
    """Hex do struct (big endian) com os valores calculados a partir de `sig` ({sinal: valor})."""
    out = bytearray()
    for _, width, fn in members:
        out += (int(fn(sig)) & ((1 << (8 * width)) - 1)).to_bytes(width, 'big')
    return out.hex()


def control_lines(sig, last=None):
    """Linhas `set <campo> <hex>` dos campos cujo valor mudou desde `last` (dict campo -> hex, atualizado aqui)."""
    lines = []
    for name, members in FIELDS:
        h = pack(members, sig)
        if last is not None:
            if last.get(name) == h: continue
            last[name] = h
        lines.append('set %s %s' % (name, h))
    return lines


def signals_of(can):
    return {n: can.get_signal(n) for n in SIGNALS}


class Car7Feeder(object):
    """Thread do runtime do iDrive 7: a cada `period` s manda ao FIFO do fakesvc o que mudou no CAN simulado."""
    def __init__(self, rt, period=1.0):
        self.rt = rt; self.period = period; self.last = {}; self.sent = 0; self._stop = threading.Event(); self._t = None

    def start(self):
        self._t = threading.Thread(target=self._loop, daemon=True); self._t.start()

    def stop(self): self._stop.set()

    def send(self):
        can = self.rt.can
        if can is None or self.rt.state != 'running' or getattr(self.rt, 'role', 'hu') != 'hu': return 0
        lines = control_lines(signals_of(can), self.last)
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
