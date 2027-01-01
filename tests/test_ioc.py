"""idemu.ioc: enlace HDLC do IOC emulado (valores sintéticos; nada vem do firmware)."""
import unittest
from idemu import ioc

PROF = {'hs_match': b'\xa0\xa1', 'hs_reply': b'\xa0\xa1\x07', 'read_len': 3, 'value_len': 4, 'overrides': {b'\x01\x02\x03': b'\x09\x00\x00\x00'}}


def frames(link_out):
    return ioc.Deframer().feed(b''.join(link_out))


class IocTests(unittest.TestCase):
    def test_roundtrip_with_escapes(self):
        for body in (b'\x01\x02', bytes((1, 0x7e, 0x7d, 0x10, 0x30, 0x7e)), bytes(range(256))):
            self.assertEqual(ioc.Deframer().feed(ioc.encode(body)), [body])

    def test_escape_uses_bit4(self):
        raw = ioc.encode(b'\x7e\x00')
        self.assertIn(b'\x7d\x6e', raw)           # 0x7e escapado = 7d 6e
        self.assertNotIn(b'\x7d\x5e', raw)

    def test_bad_fcs_is_dropped(self):
        raw = bytearray(ioc.encode(b'\x01\x02\x03')); raw[2] ^= 1
        self.assertEqual(ioc.Deframer().feed(bytes(raw)), [])

    def test_split_stream(self):
        raw = ioc.encode(b'\x01\x02\x03'); d = ioc.Deframer(); out = []
        for i in range(len(raw)): out += d.feed(raw[i:i + 1])
        self.assertEqual(out, [b'\x01\x02\x03'])

    def test_sabm_gets_ua_and_resets(self):
        out = []; l = ioc.Link(PROF, out.append); l.vs = 5
        l.frame(b'\x01\x3f'); self.assertEqual(frames(out), [b'\x01\x73']); self.assertEqual(l.vs, 0)

    def test_handshake_and_read(self):
        out = []; l = ioc.Link(PROF, out.append)
        l.frame(b'\x01\x00\xa0\xa1\x00')            # I-frame N(S)=0 com o pedido de abertura
        l.frame(b'\x01\x22\x05\x06\x07')            # N(S)=1, leitura sem override: valor zero
        l.frame(b'\x01\x44\x01\x02\x03')            # N(S)=2, com override
        r = frames(out)
        self.assertEqual([f[2:] for f in r], [b'\xa0\xa1\x07', b'\x05\x06\x07\0\0\0\0', b'\x01\x02\x03\x09\0\0\0'])
        self.assertEqual([f[1] >> 1 & 7 for f in r], [0, 1, 2])      # N(S) das respostas
        self.assertEqual([f[1] >> 5 for f in r], [1, 2, 3])          # N(R) acompanha os recebidos

    def test_out_of_order_and_unknown(self):
        out = []; l = ioc.Link(PROF, out.append)
        l.frame(b'\x01\x04\x05\x06\x07')            # N(S)=2 quando se espera 0: só repete o RR
        l.frame(b'\x01\x00\x09')                    # mensagem desconhecida: só confirma
        r = frames(out)
        self.assertEqual([f[1] for f in r], [0x01, 0x21])


if __name__ == '__main__':
    unittest.main()
