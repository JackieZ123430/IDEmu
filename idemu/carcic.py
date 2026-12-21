"""CIC: o CAN simulado como `Status` MOST dos FBlocks Vehicle (0x05) e KombiInterface (0xE0), instância 0.

São os mesmos proxies (CPxyVehicle, CPxyKombiInterface) do iDrive 6, com os mesmos FktIDs e formatos, conferidos nos decodificadores do HmiMain da 008_090_002
(docs/CIC.md, "Dados do veículo"); por isso os valores vêm de `most.MostCar`. O que muda aqui é o transporte (telegramas MTP pelo stub do HmiMain) e as propriedades que o CIC
exige e o iDrive 6 recebe por outro caminho: unidades (0x22D/0xC12) e relógio (0x515).
O HMI só assina um FBlock que apareceu no registro MOST, e a instância tem de ser a 0 (m_FactoryInstID_CHAMP2): com 1, 2 e 3 ele não pede nada.
"""
import struct
import threading
import time
from . import most

MMI = (0x10, 1)                # ManMachineInterface: idioma e unidades. O HMI é servidor e também cliente dele, mas o cliente só o acha se for anunciado
DEVICES = ((0x05, 0), (0xE0, 0), MMI)
POWER = (0xD1, 2)              # SystemFunctionPowerMode: o HMI já o conhece (não precisa ser anunciado)
# enviadas mesmo sem assinatura: o HMI as usa, mas nem sempre pede
PUSH = {(0x05, 0): (0x21F, 0x224, 0x22D, 0xC12, 0xC1F), MMI: (0x200, 0x202, 0x222), (0xE0, 0): (0x504, 0x509, 0x510, 0x511, 0x512, 0x515), POWER: (0x430,)}
OP_STATUS = most.MostMessage.OP_STATUS


class _Bridge(object):
    """O pedaço da ponte MOST do iDrive 6 que o MostCar usa, em cima do VirtualZBE."""
    def __init__(self, zbe): self.zbe = zbe; self.subs = {}

    def publish(self, fblock, fkt, data, inst=0):
        self.zbe.status(fblock, inst, fkt, data); return 1


class CicCar(most.MostCar):
    PERIOD = 0.5

    def __init__(self, zbe):
        most.MostCar.__init__(self, _Bridge(zbe)); self.zbe = zbe; self._lock = threading.Lock()
        self.units = bytearray(b'\1' * 7)      # data, hora, temperatura, distância, consumo, pressão, combustível (1 = métrico, 24 h)

    def status_for(self, fblock, inst, fkt):
        if (fblock, inst) == self.VEHICLE:
            if fkt == 0x22d: return b'\0\0' + b'\1' * 8            # CCurrentUnitsStatus: u16 | 8 x u8 (1 = métrico)
            if fkt == 0xc12: return b'\0\0' + b'\1' * 9            # CCurrentUnitsStatusExt: idem + u8
            if fkt == 0xc1f: return b'\1' * 12                     # CNewCurrentUnitsStatusExt: 12 x u8
        if (fblock, inst) == self.KOMBI and fkt == 0x515:          # CShowTimeDate: u16 | u8 | h | min | s | dia | dia da semana | mês | u16 ano
            t = time.localtime()
            return struct.pack('>HBBBBBBBH', 0, 0, t.tm_hour, t.tm_min, 0, t.tm_mday, t.tm_wday + 1, t.tm_mon, t.tm_year)
        if (fblock, inst) == MMI:
            if fkt == 0x200 and self.zbe.language: return bytes([self.zbe.language])      # CCurrentLanguage: u8 (cic.LANGUAGES)
            if fkt in (0x202, 0x222): return b'\0\0' + bytes(self.units)                  # C(New)CurrentUnits: posição (0, 0 = todos os campos) | 7 x u8
            return None
        if fblock in (0x05, 0xE0) or (fblock, inst, fkt) == POWER + (0x430,): return most.MostCar.status_for(self, fblock, inst, fkt)
        return None

    def announce(self):
        for fb, inst in DEVICES: self.zbe.announce(fb, inst)
        with self._lock:
            for k, fkts in PUSH.items(): self.bridge.subs.setdefault(k, {}).update({f: 0 for f in fkts})

    def on_subscribe(self, fblock, inst, fkts, data):
        """Notification.Set do HMI: confirma (sem isso ele não segue para as próximas assinaturas) e manda o valor atual."""
        with self._lock:
            self.bridge.subs.setdefault((fblock, inst), {}).update({f: 0 for f in fkts})
            self.zbe.status(fblock, inst, 0x001, data)
            for f in fkts:
                v = self.status_for(fblock, inst, f)
                if v is not None: self._sent[(fblock, inst, f)] = v; self.zbe.status(fblock, inst, f, v)

    def on_set(self, fblock, inst, fkt, data):
        """Set do HMI no 10.1 (menu Sprache/Einheiten): guarda e devolve como Status. Unidades: posição x, y | valor(es); x = 0 = todos os campos."""
        if (fblock, inst) != MMI: return
        with self._lock:
            if fkt == 0x200 and len(data) == 1:
                self.zbe.language = data[0]; self.zbe.set_language(data[0])
            elif fkt in (0x202, 0x222) and len(data) >= 3 and data[1] == 0 and data[0] <= 7:
                if data[0]: self.units[data[0] - 1] = data[2]
                elif len(data) == 9: self.units[:] = data[2:]
                else: return
            else: return
        self.publish_all()
