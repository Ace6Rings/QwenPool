# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
import pathlib,tempfile,unittest,os
import hardware_catalog as h
class CatalogTests(unittest.TestCase):
    def test_weak_unknown_and_amd_hardware(self):
        self.assertEqual(h.advise(h.Hardware('Linux','x86_64',4,4096,None,())),())
        rows=h.advise(h.Hardware('Windows','amd64',4,4096,2500,()))
        self.assertEqual([r.model for r in rows],['SmolLM2 135M Q4_K_M','Qwen2.5-Coder 0.5B Q4_K_M'])
        rows=h.advise(h.Hardware('Windows','amd64',20,32768,20000,(h.GPU('AMD',8192),)))
        self.assertIn('Qwen4 35B A3B IQ3',[r.model for r in rows]);self.assertNotIn('Muse Glimmer 1.5',[r.model for r in rows]);self.assertEqual(sum(r.qualification=='Exact Windows pilot' for r in rows),1)
        self.assertTrue(any('Vulkan' in r.engine for r in rows))
    def test_high_vram_is_only_exploratory_glimmer(self):
        rows=h.advise(h.Hardware('Linux','x86_64',16,65536,30000,(h.GPU('NVIDIA',16384),)))
        self.assertTrue(any(r.model=='Muse Glimmer 1.5' and r.qualification=='Exploratory only' for r in rows));self.assertFalse(any(r.qualification=='Exact Windows pilot' for r in rows));self.assertTrue(any('CUDA' in r.engine for r in rows))
    def test_same_luid_deduplicates_but_distinct_adapters_never_combine(self):
        gpu=h.GPU('AMD',8192)
        self.assertEqual(h._logical_gpu_observations([((1,2),gpu),((1,2),gpu),((1,3),gpu)]),(gpu,gpu))
        self.assertEqual(h._logical_gpu_observations([((0,0),gpu),((0,0),gpu)]),(gpu,gpu))
        info=h.Hardware('Windows','amd64',20,65536,22000,(gpu,gpu))
        self.assertNotIn('Muse Glimmer 1.5',[x.model for x in h.advise(info)])
        self.assertIn('not combined',h.render(info))
    def test_conflicting_luid_loses_capacity_claim(self):
        rows=[((1,2),h.GPU('AMD',8192)),((1,2),h.GPU('AMD',16384)),((1,2),h.GPU('AMD',8192))]
        self.assertEqual(h._logical_gpu_observations(rows),(h.GPU('Other',None),))
    def test_sysfs_fixture_parses_only_device_data(self):
        with tempfile.TemporaryDirectory() as td:
            p=pathlib.Path(td)/'card0'/'device';p.mkdir(parents=True);(p/'vendor').write_text('0x1002');(p/'mem_info_vram_total').write_text(str(8*1024**3))
            self.assertEqual(h.linux_gpus(pathlib.Path(td)),(h.GPU('AMD',8192),))
    @unittest.skipUnless(os.environ.get('QWENPOOL_TEST_HARDWARE'),'Optional native aggregate hardware probe')
    def test_native_readonly_probe(self):
        info=h.inspect();self.assertGreater(info.ram_mib,0);self.assertGreater(info.free_mib,0);self.assertGreater(info.cores,0);self.assertEqual(type(info.gpus),tuple)
