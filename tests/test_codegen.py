"""Perfil de codificação -> tabela do guest (codegen) e tela de coding (coding): coerência com o dicionário inteiro, cache dos metadados e backups. Sem emulador."""
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from idemu import catalog, codegen, coding, swfl  # noqa: E402
from test_coding import fake_lib                  # noqa: E402


def rows_of(tab):
    return [struct.unpack_from('<HHBB', tab, i) for i in range(0, len(tab), 6)]


def shift_of(mask):
    return (mask & -mask).bit_length() - 1


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='idemu-t')
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)


class Profile(unittest.TestCase):
    def table(self, **cd):
        return codegen.build_table(codegen.profile_for({'chassis': 'F30', 'brand': 'bmw', 'coding': cd}))

    def test_everything_the_wizard_offers_exists_in_the_dictionary(self):
        """Uma opção do assistente que não existe no dicionário some da tabela só com um aviso no log: o carro virtual ficaria com a codificação errada."""
        for hv in catalog.HU_VARIANTS:
            self.assertEqual(self.table(display=hv['display'], hu_variant=hv['id'])[2], [], hv['id'])
        for code, _ in catalog.DISPLAYS:
            self.assertEqual(self.table(display=code)[2], [], code)
        for code, _ in catalog.LANGS:
            self.assertEqual(self.table(language=code)[2], [], code)
        for navi in catalog.NAVI_NAMES:
            self.assertEqual(self.table(navi=navi)[2], [], navi)
        for m in range(1, 13):
            self.assertEqual(self.table(month=m)[2], [], m)

    def test_exactly_one_master_language(self):
        for code, _ in catalog.LANGS:
            p = codegen.profile_for({'coding': {'language': code}})
            self.assertEqual([k for k, v in p.items() if k.startswith('LANGUAGE_') and v == 'master'], [codegen.LANG_FEATURE[code]])

    def test_display_is_split_into_size_and_resolution(self):
        p = codegen.profile_for({'coding': {'display': '6_5_800x480'}})
        self.assertEqual((p['CID_DISPLAY_SIZE'], p['CID_DISPLAY_RES'], p['DISPLAY_VARIANTE']), ('6_5', '800_480', 'schmales_display'))
        p = codegen.profile_for({'coding': {}})
        self.assertEqual((p['CID_DISPLAY_SIZE'], p['CID_DISPLAY_RES'], p['DISPLAY_VARIANTE']), ('10_25', '1440_540', 'breites_display'))

    def test_entrynav_has_no_touch(self):
        touch = [k for k in codegen.profile_for({}) if k.startswith('ZBE_TOUCH')]
        self.assertTrue(touch)
        self.assertEqual({codegen.profile_for({'coding': {'hu_variant': 'entrynav'}})[k] for k in touch}, {0})
        self.assertEqual({codegen.profile_for({'coding': {'hu_variant': 'business'}})[k] for k in touch}, {1})

    def test_month_and_extra(self):
        self.assertEqual(codegen.profile_for({'coding': {'month': '10'}})['A4A_PROD_MONTH'], 'okt')
        p = codegen.profile_for({'coding': {'lci': 1, 'extra': {'LCI': 0, 'COMPASS': 1}}})
        self.assertEqual((p['LCI'], p['COMPASS']), (0, 1))                       # o que o usuário codificou vence o assistente
        self.assertEqual(codegen.profile_for({'coding': {'extra': None}})['LCI'], 1)

    def test_legacy_navigation_values(self):
        self.assertEqual(codegen.navi_value('navi_professional', 'us'), 'us')
        self.assertEqual(codegen.navi_value('navi_business', 'BR'), 'ece')
        self.assertEqual(codegen.navi_value(True), 'ece')
        self.assertEqual(codegen.navi_value('japan', 'DE'), 'japan')
        for empty in (None, '', False):
            self.assertEqual(codegen.navi_value(empty, 'US'), 'keine_navi')


class Table(unittest.TestCase):
    def test_every_single_byte_option_round_trips(self):
        """Para as ~1300 variáveis: gravar cada opção pelo nome e ler de volta pela máscara dá o valor do dicionário, sem tocar em bits de outra variável."""
        checked = 0
        for name, rows in codegen.load_dict().items():
            e = rows[0]
            if e.get('end', e['byte']) > e['byte'] or not e['mask']:
                continue
            for o in coding._options(name, rows):
                tab, n, warn = codegen.build_table({name: o['raw']})
                self.assertEqual((n, warn, len(tab)), (1, [], 6), (name, o))
                blk, byte, mask, val = rows_of(tab)[0]
                self.assertEqual((blk, byte, mask), (e['blk'], e['byte'] + e['e'], e['mask']), name)
                self.assertEqual(val & ~mask, 0, name)
                self.assertEqual(val >> shift_of(mask), o['value'], (name, o))
                checked += 1
        self.assertGreater(checked, 2000)

    def test_number_and_text_give_the_same_row(self):
        self.assertEqual(codegen.build_table({'STARTUP_TYPE': 'animation'}), codegen.build_table({'STARTUP_TYPE': 2}))
        self.assertEqual(rows_of(codegen.build_table({'STARTUP_TYPE': 2})[0])[0][2:], (6, 4))      # máscara 0b110: o valor 2 vira 0b100

    def test_bad_entries_warn_and_do_not_drop_the_others(self):
        tab, n, warn = codegen.build_table({'NAO_EXISTE': 1, 'STARTUP_TYPE': 'xx', 'COMPASS': 1})
        self.assertEqual((n, len(tab)), (1, 6))
        self.assertEqual(len(warn), 2)
        self.assertIn('NAO_EXISTE', warn[0])
        self.assertIn('animation', warn[1])                                       # o aviso diz quais opções valem

    def test_enum_values(self):
        v = codegen.enum_values('STARTUP_TYPE')
        self.assertEqual(len(v), len(set(v)))
        self.assertNotIn('VariantVal', v)
        self.assertEqual(codegen.enum_values('NAO_EXISTE'), [])


class Defaults(TempDirCase):
    def test_rotated_immediate(self):
        p = os.path.join(self.dir, 'l.so')
        fake_lib(p, [('nbtSysetDefaults_getCbfHMI_CB_FROT', 0xe3a00f41),          # mov r0,#0x104 (0x41 ror 30)
                     ('nbtSysetDefaults_getCbfHMI_CB_FTOP', 0xe3a00102)])         # mov r0,#0x80000000 (2 ror 2)
        self.assertEqual(coding._read_defaults(p)[1], {'ROT': 0x104, 'TOP': 0x80000000})

    def test_not_elf32(self):
        p = os.path.join(self.dir, 'l.so')
        for head in (b'MZ' + b'\0' * 60, b'\x7fELF\x02' + b'\0' * 60):
            with open(p, 'wb') as f:
                f.write(head)
            with self.assertRaises(ValueError):
                coding._read_defaults(p)


class Meta(TempDirCase):
    """load_meta: extrai uma vez do SWFL e guarda em coding_meta.json."""
    def setUp(self):
        TempDirCase.setUp(self)
        self.calls = []
        self.tmpdirs = []
        self.with_lib = True
        self.env = {'chassis': 'F30', 'swfl': {'hmi': '/x/swfl_00002720.bin.007_051_002'}, 'coding': {'language': 'pt_BR', 'extra': {'COMPASS': 1}}}

        def extract(sw, tmp, select, progress=None):
            self.calls.append(sw)
            self.tmpdirs.append(tmp)
            self.assertTrue(select(None, 'libhmicoding.so', None))
            self.assertFalse(select(None, 'libhmicom.so', None))
            if self.with_lib:
                os.makedirs(os.path.join(tmp, 'opt', 'lib'))
                fake_lib(os.path.join(tmp, 'opt', 'lib', 'libhmicoding.so'), [('nbtSysetDefaults_getCbfHMI_CB_FCOMPASS', 0xe3a00000),
                                                                              ('nbtSysetDefaults_getCbfNOVO_GRUPO_CB_FSTARTUP_TYPE', 0xe3a00001)])
        p = mock.patch.object(swfl, 'extract', extract)
        p.start()
        self.addCleanup(p.stop)

    def test_extracted_once_and_cached_until_the_package_changes(self):
        m = coding.load_meta(self.env, self.dir)
        self.assertEqual((m['groups']['COMPASS'], m['defaults']), ('HMI', {'COMPASS': 0, 'STARTUP_TYPE': 1}))
        self.assertEqual(coding.load_meta(self.env, self.dir), m)
        self.assertEqual(len(self.calls), 1)
        coding.load_meta(self.env, self.dir, refresh=True)
        self.assertEqual(len(self.calls), 2)
        self.env['swfl']['hmi'] = '/x/swfl_00002720.bin.008_000_000'
        coding.load_meta(self.env, self.dir)
        self.assertEqual(len(self.calls), 3)
        self.assertFalse([t for t in self.tmpdirs if os.path.exists(t)])           # nada extraído do firmware fica para trás

    def test_corrupt_or_old_cache_is_rebuilt(self):
        p = os.path.join(self.dir, 'coding_meta.json')
        for junk in ('{', json.dumps({'version': -1, 'swfl': os.path.basename(self.env['swfl']['hmi'])})):
            with open(p, 'w') as f:
                f.write(junk)
            self.assertIn('COMPASS', coding.load_meta(self.env, self.dir)['groups'])
        self.assertEqual(len(self.calls), 2)

    def test_package_without_the_library(self):
        self.with_lib = False
        with self.assertRaises(ValueError):
            coding.load_meta(self.env, self.dir)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'coding_meta.json')))
        self.assertFalse(os.path.exists(self.tmpdirs[0]))

    def test_describe(self):
        coding.backup(self.env, self.dir, 'n')
        d = coding.describe(self.env, self.dir)
        p = {x['name']: x for x in d['params']}
        self.assertEqual(len(p), len(d['params']))
        self.assertEqual((d['params'][0]['name'], p['language']['value'], p['language']['virtual']), ('language', 'pt_BR', True))
        self.assertTrue({c for c, _ in catalog.LANGS} <= {o['value'] for o in p['language']['options']})
        self.assertEqual((p['COMPASS']['factory'], p['COMPASS']['value'], p['COMPASS']['coded'], p['COMPASS']['popular']), (0, 1, True, 'Display'))
        self.assertEqual((p['STARTUP_TYPE']['factory'], p['STARTUP_TYPE']['value'], p['STARTUP_TYPE']['coded']), (1, 1, False))
        self.assertEqual({'id': 'NOVO_GRUPO', 'label': 'Novo Grupo'}, [g for g in d['groups'] if g['id'] == 'NOVO_GRUPO'][0])
        self.assertEqual({x['group'] for x in d['params'][1:]}, {g['id'] for g in d['groups']})
        self.assertNotIn('ENT_GEN_META_DATA', p)                                   # campo de vários bytes: a tabela do guest não sabe gravar
        self.assertEqual([b['note'] for b in d['backups']], ['n'])
        self.assertTrue(set(d['popular_order']) <= set(p))                         # nenhum destaque aponta para um parâmetro inexistente
        for x in d['params'][1:]:
            self.assertTrue(all(0 <= o['value'] <= x['max'] for o in x['options']), x['name'])
            self.assertTrue(x['value'] is None or 0 <= x['value'] <= x['max'], x['name'])

    def test_everything_shown_can_be_applied_back(self):
        """O que a tela mostra como valor atual ou opção é aceito por apply_changes e chega à tabela sem avisos."""
        params = coding.describe(self.env, self.dir)['params'][1:]
        env = {'coding': {}}
        coding.apply_changes(env, {x['name']: x['options'][-1]['value'] for x in params if x['options']})
        self.assertEqual(codegen.build_table(codegen.profile_for(env))[2], [])


class ApplyAndBackup(TempDirCase):
    def test_failed_change_leaves_extra_untouched(self):
        env = {'coding': {'extra': {'COMPASS': 1}}}
        with self.assertRaises(ValueError):
            coding.apply_changes(env, {'STARTUP_TYPE': 2, 'COMPASS': 99})
        self.assertEqual(env['coding']['extra'], {'COMPASS': 1})

    def test_bool_and_before_after(self):
        env = {}
        self.assertEqual(coding.apply_changes(env, {'COMPASS': True}), [('COMPASS', None, 1)])
        self.assertEqual(coding.apply_changes(env, {'COMPASS': False}), [('COMPASS', 1, 0)])
        self.assertEqual(coding.apply_changes(env, {'COMPASS': None}), [('COMPASS', 0, None)])
        self.assertEqual(env, {'coding': {'extra': {}}})
        with self.assertRaises(ValueError):
            coding.apply_changes(env, {'COMPASS': -1})

    def test_list_skips_damaged_files_and_keeps_newest_first(self):
        self.assertEqual(coding.list_backups(self.dir), [])
        ids = []
        for stamp in ('20260101-000000', '20260102-000000', '20260103-000000'):
            with mock.patch.object(coding.time, 'strftime', return_value=stamp):
                ids.append(coding.backup({'coding': {'vin': 'V'}}, self.dir))
        with open(os.path.join(self.dir, 'coding_backups', '20260104-000000.json'), 'w') as f:
            f.write('{')
        self.assertEqual([b['id'] for b in coding.list_backups(self.dir)], ids[::-1])
        self.assertEqual(coding.read_backup(self.dir, ids[0])['vin'], 'V')

    def test_old_backups_go_first(self):
        for i in range(33):
            with mock.patch.object(coding.time, 'strftime', return_value='202601%02d-000000' % (i % 28 + 1) if i < 28 else '202602%02d-000000' % (i - 27)):
                last = coding.backup({}, self.dir)
        ids = [b['id'] for b in coding.list_backups(self.dir)]
        self.assertEqual((len(ids), ids[0], ids[-1]), (30, last, '20260104-000000'))

    def test_backup_id_cannot_leave_the_folder(self):
        for bad in ('', None, '../env', '/etc/passwd', '1/2'):
            with self.assertRaises(ValueError):
                coding.read_backup(self.dir, bad)


if __name__ == '__main__':
    unittest.main()
