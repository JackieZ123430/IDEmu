"""Tabela do gerenciador de áudio do iDrive 8 (tools/mgu/gen_audio.py), com um XML inventado: nada do firmware entra no repositório."""
import importlib.util, os, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location('gen_audio', os.path.join(ROOT, 'tools/mgu/gen_audio.py'))
gen = importlib.util.module_from_spec(spec); spec.loader.exec_module(gen)

XML = b'''<?xml version="1.0"?>
<Config><routing>
 <sourcelist><source name="Usb"><id>7</id><domain_id>2</domain_id><connection_formats>3, 4</connection_formats><!-- A,B --></source></sourcelist>
 <sinklist>
  <sink name="Front"><id>8</id><domain_id>2</domain_id><connection_formats>3</connection_formats><sound_properties>50,51</sound_properties><!-- SP_X, SP_SINK_STATE--></sink>
  <sink name="Plain"><id>9</id><domain_id>2</domain_id></sink>
 </sinklist>
 <gatewaylist><gateway name="Gw"><src_id>10</src_id><src_domain_id>2</src_domain_id><src_connection_formats>5</src_connection_formats></gateway></gatewaylist>
</routing></Config>'''


def entry(name, data, mode=0o100644):
    n = name.encode() + b'\0'
    h = b'070701' + b''.join(b'%08X' % v for v in (1, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(n), 0))
    b = h + n; b += b'\0' * (-len(b) % 4) + data
    return b + b'\0' * (-len(b) % 4)


class AudioTable(unittest.TestCase):
    def test_table(self):
        self.assertEqual(gen.table(XML, [('1', '7')]).splitlines(), ['S 7 2 1 3,4 Usb', 'S 10 2 1 5 Gw', 'D 8 2 3 51 Front', 'D 9 2 - 0 Plain', 'A 1 7 Alias7'])

    def test_second_cpio(self):
        """A imagem é mais de um cpio em sequência, com zeros no meio; o arquivo está no segundo."""
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'base.cpio')
            with open(p, 'wb') as f: f.write(entry('a', b'x') + entry('TRAILER!!!', b'', 0) + b'\0' * 512 + entry('r/etc/' + gen.CONF, XML) + entry('TRAILER!!!', b'', 0))
            self.assertEqual(gen.cpio_file(p, gen.CONF), XML)
            with self.assertRaises(SystemExit): gen.cpio_file(p, 'nao/existe')


if __name__ == '__main__': unittest.main()
