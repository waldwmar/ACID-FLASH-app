import unittest

from src.core.device_database import DeviceDatabase


class DeviceDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.database = DeviceDatabase()

    def test_searches_codename(self):
        matches = self.database.search('merlinx')
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].model, 'Redmi Note 9')

    def test_searches_alias(self):
        matches = self.database.search('Redmi Note 8T')
        self.assertIn('ginkgo', {item.codename for item in matches})

    def test_identifies_from_device_codename(self):
        matches = self.database.identify({'Zařízení': 'merlinx', 'Model': 'M2003J15SG'})
        self.assertEqual([item.codename for item in matches], ['merlinx'])

    def test_identifies_from_exact_model_alias_when_codename_unknown(self):
        matches = self.database.identify({'Model': 'Redmi Note 8T', 'Zařízení': 'nezjištěno'})
        self.assertIn('ginkgo', [item.codename for item in matches])

    def test_unknown_device_is_not_guessed(self):
        self.assertEqual(self.database.identify({'Model': 'Unknown Phone 9000', 'Zařízení': 'mystery'}), [])

    def test_database_records_have_sources(self):
        self.assertGreaterEqual(len(self.database.records), 40000)
        self.assertTrue(all(record.source for record in self.database.records))

    def test_searches_google_pixel_codename(self):
        matches = self.database.search('shiba')
        self.assertEqual([(item.model, item.codename) for item in matches], [('Pixel 8', 'shiba')])

    def test_searches_oneplus_device(self):
        matches = self.database.search('OnePlus 12')
        self.assertIn('waffle', {item.codename for item in matches})

    def test_huawei_legacy_record_is_marked(self):
        matches = [r for r in self.database.search('charlotte') if r.model == 'Huawei P20 Pro']
        self.assertEqual(len(matches), 1)
        self.assertIn('no longer maintained', matches[0].catalogue_note)


if __name__ == '__main__':
    unittest.main()


class DeviceDatabaseLayersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = DeviceDatabase()

    def test_google_layer_identifies_unlisted_device(self):
        matches = self.database.identify({'Zařízení': 'willow', 'Model': 'willow'})
        self.assertTrue(matches)
        self.assertIn('Redmi Note 8T', {item.model for item in matches})

    def test_lineage_specs_and_rom_note(self):
        record = self.database.search('shiba')[0]
        self.assertIn('Tensor', record.soc)
        self.assertTrue(record.ram)
        self.assertIn('Bootloader unlock', record.rom_note)

    def test_usb_identification(self):
        identity = self.database.identify_usb('2717', 'ff40')
        self.assertIsNotNone(identity)
        self.assertIn('Xiaomi', identity.vendor)
        self.assertIn('MTP', identity.modes)
        edl = self.database.identify_usb('05c6', '9008')
        self.assertIn('EDL', edl.modes[0])
        self.assertIsNone(self.database.identify_usb('0000', '0000'))

    def test_tac_identification_uses_first_eight_digits(self):
        record = self.database.identify_tac('863024071234567')
        self.assertIsNotNone(record)
        self.assertEqual(record.tac, '86302407')
        self.assertIn('REDMI NOTE 14S', record.model)
        self.assertIsNone(self.database.identify_tac('12345'))

    def test_ios_identification(self):
        self.assertEqual(self.database.identify_ios('iPhone14,2'), 'iPhone 13 Pro')
        self.assertIn('iPad Air', self.database.identify_ios('iPad13,1'))
        self.assertEqual(self.database.identify_ios('iPhone99,9'), '')

    def test_meta_counts_and_hashes(self):
        counts = self.database.counts()
        self.assertGreater(counts['google'], 50000)
        self.assertGreater(counts['tac'], 200000)
        self.assertGreater(counts['lineage'], 700)
        import hashlib
        from pathlib import Path
        data_dir = Path(__file__).resolve().parents[1] / 'src' / 'core' / 'data'
        for name, expected in self.database.meta['sha256'].items():
            digest = hashlib.sha256((data_dir / name).read_bytes()).hexdigest()
            self.assertEqual(digest, expected, name)

    def test_notes_overlay_roundtrip(self):
        import tempfile
        from pathlib import Path
        from src.core.device_database import DeviceNotesStore
        with tempfile.TemporaryDirectory() as temp:
            store = DeviceNotesStore(Path(temp) / 'notes.json')
            store.set('sweet', firmware='https://example.invalid/fw', issues='kamera')
            self.assertEqual(store.get('SWEET')['issues'], 'kamera')
            exported = store.export_json()
            other = DeviceNotesStore(Path(temp) / 'other.json')
            self.assertEqual(other.import_json(exported), 1)
            self.assertEqual(other.get('sweet')['firmware'], 'https://example.invalid/fw')

    def test_refresh_google_catalog_with_mock_fetcher(self):
        import tempfile
        from pathlib import Path
        rows = ['Retail Branding,Marketing Name,Device,Model']
        rows += [f'Brand{i},Phone {i},code{i},M{i}' for i in range(1500)]
        raw = ('\n'.join(rows)).encode('utf-16')
        with tempfile.TemporaryDirectory() as temp:
            database = DeviceDatabase(cache_dir=Path(temp))
            result = database.refresh_google_catalog(fetcher=lambda: raw)
            self.assertEqual(result['google_rows'], 1500)
            self.assertTrue(database.search('code42'))
