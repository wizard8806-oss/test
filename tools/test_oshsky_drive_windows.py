import unittest
from analyze_oshsky_drive_windows import analyze, interval


class Intervals(unittest.TestCase):
    @staticmethod
    def fault(t, number, **extra):
        return dict(kind='response', cycle=1, address=3610, response_elapsed=t, ok=True,
                    words=[27428,10+t]+[9]*4+[1]*4+[10+t]*4+[number]*4) | extra

    def test_split_sessions_and_disconnected_reader(self):
        for boundary in ({'kind':'header'}, {'kind':'summary'},
                         {'kind':'response', 'address':3640, 'ok':False}):
            with self.subTest(boundary=boundary):
                result = analyze([self.fault(0,1), boundary, self.fault(6,2)])
                self.assertEqual(result['drives'][0]['adjacent'], 0)
                self.assertEqual(result['reception']['over_1.6_3610'], 0)

    def test_zero_sequence_does_not_confirm_a_retained_code(self):
        result = analyze([self.fault(0,0)])
        self.assertEqual(result['drives'][0]['code_9'], 0)
        self.assertEqual(result['drives'][0]['faultQ1'], 1)
        self.assertEqual(result['drives'][0]['missing_sequence'], 1)

    def test_missing_or_invalid_metadata_cannot_be_a_good_sample(self):
        for fields in ({'ok':'false'}, {'response_elapsed':float('nan')}, {'cycle':None}):
            with self.subTest(fields=fields):
                result = analyze([self.fault(0,1,**fields)])
                self.assertEqual(result['reception']['bad_3610'], 1)
                self.assertEqual(result['drives'][0]['code_9'], 0)

    def test_repeated_cycle_number_cannot_bridge_a_new_header(self):
        main = dict(kind='response',cycle=1,address=2500,response_elapsed=1,ok=True,
                    words=[0]*8+[5,27401,1,0,2,1])
        result = analyze([main, {'kind':'header'}, self.fault(3,1)])
        self.assertEqual(result['reception']['pairs'], 0)

    def test_normal_pair_still_records_six_ticks(self):
        result = analyze([self.fault(0,1), self.fault(6,2)])
        self.assertEqual(result['drives'][0]['ticks_6'], 1)
        self.assertEqual(result['drives'][0]['code_9'], 2)

    def test_elapsed_time_restart_discards_old_pair(self):
        result = analyze([self.fault(4,1), self.fault(2,2), self.fault(8,3)])
        self.assertEqual(result['reception']['clock_breaks'], 1)
        self.assertEqual(result['drives'][0]['ticks_6'], 1)

    def test_wrap(self):
        self.assertEqual(interval((1,65534,65533,65535),(5,2,1,1)), ('adjacent',4))

    def test_missing(self):
        for prev, next_, expected in [
            ((0,2,2,0),(4,6,5,1),'no_baseline'),
            ((0,2,2,1),(4,6,5,3),'skipped_or_reset'),
            ((0,45,44,3),(4,1,1,1),'gap_or_reset'),
            ((0,2,2,1),(1,2,2,1),'clock_static'),
            ((0,2,2,1),(17,19,18,2),'gap_or_reset'),
            ((0,2,2,1),(4,6,2,1),'unchanged')]:
            self.assertEqual(interval(prev,next_), (expected,None))

    def test_split(self):
        def reply(addr, t, words):
            return dict(kind='response',cycle=1,address=addr,response_elapsed=t,ok=True,words=words)
        a = reply(2500,1,[0]*8+[5,27401,1,0,2,1])
        b = reply(3610,3,[27428,7]+[0]*4+[1]*4+[6]*4+[3]*4)
        report = analyze([a,b])
        self.assertEqual(report['reception']['max_skew'],2)
        self.assertEqual([s['Q_disagreement'] for s in report['drives']],[0,1,0,0])
        b['words'][0]=0
        self.assertEqual(analyze([a,b])['reception']['pairs'],0)
