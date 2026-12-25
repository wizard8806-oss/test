"""Exercise the PnP matching rules without Windows or connected devices."""
import unittest

from oshsky_bench_ports import _resolve, BindingError


class Ports(unittest.TestCase):
    def setUp(self):
        self.current = [("COM31", 31), ("COM2", 2), ("COM20", 20)]
        self.names = {2: "Prolific USB-to-Serial Comm Port (COM2)",
                      31: "MOXA USB Serial Port (COM31)", 10: "port hub",
                      11: "UPort 1130", 30: "other adapter"}
        self.parent = {31: 10, 10: 11}
        self.stopped = set()

    def resolve(self):
        return _resolve(self.current, self.names.__getitem__, self.parent.get,
                        lambda n: n not in self.stopped)

    def test_current_pair_and_grandparent(self):
        self.assertIs(self.resolve(), True)
        self.parent[31] = 11
        self.assertIs(self.resolve(), True)

    def test_unrelated_up_to_date_name_is_insufficient(self):
        self.parent[31] = 30
        with self.assertRaisesRegex(BindingError, "ancestry"):
            self.resolve()

    def test_missing_moved_or_duplicate_port(self):
        for current in (self.current[1:], self.current[:1],
                        self.current + [("COM31", 30)], [("COM2", 2), ("COM3", 31)]):
            self.current = current
            with self.assertRaises(BindingError):
                self.resolve()

    def test_wrong_model_or_brand(self):
        for node, name in ((2, "USB Serial"), (31, "USB Serial"), (11, "UPort 1130I")):
            original = self.names[node]
            self.names[node] = name
            with self.assertRaises(BindingError):
                self.resolve()
            self.names[node] = original

    def test_inactive_or_problem(self):
        for n in (2, 31, 11):
            self.stopped = {n}
            with self.assertRaises(BindingError):
                self.resolve()

    def test_api_errors_are_not_success(self):
        del self.names[10]
        with self.assertRaises(KeyError):
            self.resolve()


if __name__ == "__main__":
    unittest.main()
