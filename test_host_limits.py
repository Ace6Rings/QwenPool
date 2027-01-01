# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
from datetime import datetime
import unittest,pathlib,tempfile
import host_limits as h,pool
class Limits(unittest.TestCase):
    def setUp(self):
        self.t=100.;self.now=datetime(2026,12,28,8,30);self.s=h.Sample(15,25,8192,20,30)
    def gate(self,policy):
        return h.Gate(policy,lambda:self.s,clock=lambda:self.t,wall=lambda:self.now)
    def test_schedule_sensor_unknown_and_ram_reserve(self):
        g=self.gate(h.Policy(cpu_limit=60,ram_limit=80,min_free_ram_mib=2048,gpu_limit=90,vram_limit=85,schedule=((0,480,600),)))
        self.assertIsNotNone(g.reason());g.sample();self.assertIsNone(g.reason())
        self.s=h.Sample(61,25,8192,20,30);self.t+=1;g.sample();self.assertIn('CPU',g.reason())
        self.s=h.Sample(15,25,512,20,30);self.t+=1;g.sample();self.assertIn('RAM',g.reason())
        self.s=h.Sample(15,25,8192,None,30);self.t+=1;g.sample();self.assertIn('GPU',g.reason())
        self.s=h.Sample(15,25,8192,20,30);self.t+=1;g.sample();self.t+=6;self.assertIn('stale',g.reason())
        g.sample();self.now=datetime(2026,12,28,12,0);self.assertIn('hours',g.reason())
    def test_rolling_actual_tokens_and_pending_reservation(self):
        g=self.gate(h.Policy(input_per_minute=100,output_per_minute=40));r=g.reserve(60,30)
        with self.assertRaises(ValueError):g.reserve(50,5)
        g.settle(r,input_tokens=35,output_tokens=12)
        self.assertEqual(g.snapshot()['input_reserved_or_used'],35)
        self.assertEqual(g.snapshot()['output_reserved_or_used'],12)
        r=g.reserve(60,25);g.settle(r,not_dispatched=True)
        self.t+=61
        self.assertEqual(g.snapshot()['input_reserved_or_used'],0)
    def test_uncertain_hold_never_expires_or_admits(self):
        g=self.gate(h.Policy(input_per_minute=500,output_per_minute=500));r=g.reserve(10,10);g.settle(r,uncertain=True)
        self.t+=1000
        self.assertEqual(g.snapshot()['output_reserved_or_used'],10)
        with self.assertRaises(ValueError):g.reserve(1,1)
        with self.assertRaises(ValueError):g.settle(r,input_tokens=1,output_tokens=1)
    def test_native_sample_is_aggregate_only(self):
        sensor=h.SystemSensor();s=sensor()
        self.assertIsNotNone(s.ram);self.assertGreater(s.free_ram_mib,0)
        self.assertIsNone(s.gpu);self.assertIsNone(s.vram)
    def test_policy_load_exact_fields(self):
        with tempfile.TemporaryDirectory() as td:
            f=pathlib.Path(td)/'policy.json'
            pool.atomic_json(f,{'cpu_limit':70,'schedule':[[0,480,600]],'unload_on_pressure':True})
            p=h.load_policy(f)
            self.assertEqual(p.schedule,((0,480,600),))
            pool.atomic_json(f,{'cpu_limit':True})
            with self.assertRaises(ValueError):h.load_policy(f)
