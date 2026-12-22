import unittest
from analyze_oshsky_drive_windows import analyze, interval


class Intervals(unittest.TestCase):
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
