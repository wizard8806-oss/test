import unittest

from oshsky_saved_rtu import records, crc16


def line(index, body):
    data = bytes.fromhex(body)
    data += crc16(data).to_bytes(2, 'little')
    tag = 'Tx' if len(data) == 8 else 'Rx'
    return (f'[22-12-2026 16:00:{index:02d}.123] TRA : codex::Device1:(local) '
            f'{tag}: [{len(data):04d}] {data.hex(" ")}\n').encode()


class SavedTrace(unittest.TestCase):
    def setUp(self):
        self.tx = line(1, '01 03 02 d0 00 01')
        self.rx = line(2, '01 03 02 00 07')

    def test_append_and_slide(self):
        start = b'begin\n' + self.tx + self.rx + b'other\n'
        rest = start[6:] + self.tx + self.rx
        rows = list(records([start, start, rest]))
        self.assertEqual([x.get('words') for x in rows], [None, [7], [7]])
        self.assertEqual(rows[-1]['cycle'], 2)

    def test_bad_crc(self):
        bad = self.rx.replace(b'00 07', b'00 08')
        self.assertFalse(list(records([self.tx + bad]))[-1]['ok'])

    def test_break(self):
        self.assertFalse(list(records([self.tx, self.rx]))[-1]['ok'])
        self.assertFalse(list(records([self.tx + b' ERR : codex:disconnect\n' + self.rx]))[-1]['ok'])

    def test_incomplete(self):
        self.assertEqual(len(list(records([self.tx + self.rx[:-1]]))), 1)
