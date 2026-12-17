"""Static Oshsky audit tests. No Windows project, PLC or network needed."""
import csv
import json
import unittest
from pathlib import Path

from audit_oshsky_r1m import (
    PDW, REVIEW, SKM, aligned_mentions, audit, check_poll_tail, dependencies, indexed, inputs,
    opc_words, overwritten, repeated, short, stats,
)
from audit_oshsky_remote_writers import decode
from build_cascade_r10 import bit, d, mov, r, w

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "source/plc/station_MC_CM55_900G_04.pdw"
ASSETS = ROOT / "docs/reports/assets/oshsky-plc-audit-20261215"


def effects(code):
    return dependencies(code, {"descriptorWords": {}, "receiveRanges": [],
                               "transmitRanges": []})


class ReferenceTests(unittest.TestCase):
    def test_different_native_file_rejected_without_writing(self):
        before = BASE.read_bytes()
        with self.assertRaisesRegex(ValueError, "Different source"):
            audit(BASE, BASE)
        self.assertEqual(before, BASE.read_bytes())

    def test_short_native_label_does_not_swallow_previous_or_next(self):
        _, code = indexed(BASE.read_bytes())
        names = [short(k) for k in code]
        i = names.index("0.45")
        self.assertEqual(names[i-1:i+2], ["60.44", "0.45", "60.46"])
        self.assertEqual(names.count("70.05"), 2)
        self.assertEqual(len(code), 1835)

    def test_literal_is_not_a_reference_and_banks_are_separate(self):
        rd, wr = effects({"a": mov(r(3605), d(3605)), "b": mov(d(3606), r(3605), False)})
        self.assertEqual(rd, {"R3605": {"b"}})
        self.assertEqual(wr, {"R3605": {"a"}, "D3606": {"b"}})

    def test_inclusive_block_and_double_word(self):
        code = {"a": w(0xf4ce, r(2660), r(3584), 9), "b": w(0xf4ad, 0, r(30), d(40))}
        rd, wr = effects(code)
        self.assertIn("R2669", rd)
        self.assertNotIn("R2670", rd)
        self.assertIn("R3593", wr)
        self.assertNotIn("R3594", wr)
        self.assertIn("R31", rd)
        self.assertIn("D41", wr)

    def test_poll_tail_checks_block_effect_and_consumers(self):
        code = {"65.CNF020": w(0xf4ce, r(100), r(3771), 7)}
        rd, wr = effects(code)
        check_poll_tail(rd, wr, {"R3780"}, {"R3780": "ResetVersion"})
        for extra in ({"read": w(0xf4ad, 0, r(3777), d(40))},
                      {"write": mov(r(3778), 0)}, {"write": mov(r(3779), 0)}):
            with self.assertRaises(ValueError):
                check_poll_tail(*effects({**code, **extra}), set(), {})
        with self.assertRaises(ValueError):
            check_poll_tail(rd, wr, {"R3778"}, {})
        with self.assertRaises(ValueError):
            check_poll_tail(rd, wr, set(), {"R3779": "External"})

    def test_relay_alias_and_contact(self):
        rd, _ = effects({"a": w(0xf4ac, 0x097b, r(2856)), "b": bit("ANDN", 983)})
        self.assertEqual(len(rd), 16)
        self.assertEqual(rd["M983"], {"a", "b"})
        self.assertNotIn("M984", rd)

    def test_bus_sources_destinations_and_scratch(self):
        code = {"a": w(0xf31b, r(3800), r(3810))}
        with self.assertRaisesRegex(ValueError, "descriptor"):
            effects(code)
        rd, wr = dependencies(code, {
            "descriptorWords": {"a": 9},
            "transmitRanges": [{"label": "a", "start": r(3818), "count": 1}],
            "receiveRanges": [{"label": "a", "start": d(240), "count": 4}]})
        self.assertIn("R3808", rd)
        self.assertNotIn("R3809", rd)
        self.assertIn("R3817", wr)
        self.assertIn("R3818", rd)
        self.assertNotIn("R3818", wr)
        self.assertIn("D243", wr)
        self.assertNotIn("D244", wr)

    def test_unreviewed_instruction_rejected(self):
        with self.assertRaises(ValueError):
            inputs({"opcode": 0xf123, "args": []})

    def test_timer_and_stack_are_not_relay_contacts(self):
        self.assertEqual(inputs(decode(w(0x427e))[0]), {"T126"})
        self.assertEqual(inputs(decode(w(0x6400))[0]), set())

    def test_conditional_overwrite_is_not_sufficient(self):
        code = {"a": w(0x4f94) + mov(r(2390), 0), "b": bit("ORG", 4) + mov(r(2390), 0)}
        self.assertEqual(overwritten(code, *effects(code)), [])
        code["b"] = w(0x4f94) + bit("OR", 4) + mov(r(2390), 0)
        self.assertEqual(overwritten(code, *effects(code))[0]["reason"], "sameBootOr")
        code = {"a": code["a"], "read": mov(d(5), r(2390), False), "b": code["b"]}
        self.assertEqual(overwritten(code, *effects(code)), [])

    def test_repeats_do_not_merge_networks_or_hide_outside_contact(self):
        code = {"a": bit("RST", 1804), "b": bit("RST", 1804), "c": bit("ORG", 1804)}
        self.assertEqual(repeated(code)[0]["networks"], ["a", "b"])
        self.assertEqual(stats(code, code), {"networks": 3, "words": 3})
        self.assertEqual(aligned_mentions(code, {"a", "b"}, {"M1804"}), ["M1804"])

    def test_external_map_includes_both_words_and_legacy_tag(self):
        opc = opc_words()
        self.assertEqual(len(set(opc.values())), 117)
        self.assertEqual(len(opc), 121)
        self.assertEqual(opc["R2669"], "codex.Device1.CL50S_TxCount")


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.result = json.loads((ASSETS / "audit.json").read_text(encoding="utf-8"))

    def test_complete_accounting(self):
        obj = self.result
        self.assertEqual((obj["pdwSha256"], obj["skmSha256"]), (PDW, SKM))
        p = obj["program"]
        self.assertEqual((p["networks"], p["used"], p["free"]), (2673, 20152, 71))
        self.assertEqual(sum(x["networks"] for x in obj["areas"].values()), p["networks"])
        self.assertEqual(sum(x["words"] for x in obj["areas"].values()) +
                         p["headerAndLeadWords"], p["used"])
        self.assertTrue(all(not x for x in obj["markers"].values()))
        self.assertEqual(sum(obj["hmi"]["frameBindings"].values()), 304)
        self.assertEqual(obj["modbus"]["transmitRanges"], 4)

    def test_first_pass_and_hmi_exclusions(self):
        groups = self.result["groups"]
        for name in ("orphanBoot", "oldManual", "port2Capture"):
            for item in ("otherAlignedMentions", "otherReaders", "otherWriters", "hmi", "opc"):
                self.assertEqual(groups[name][item], [])
        self.assertEqual(groups["port2StillMapped"]["hmi"], ["R3585", "R3586"])
        self.assertEqual(groups["port2StillMapped"]["opc"], ["R2669"])
        self.assertEqual(groups["manualStillMapped"]["hmi"], ["R2420", "R2421", "R2422", "R2423"])
        self.assertEqual(groups["driveStillMapped"]["hmi"], ["R3620", "R3621", "R3622", "R3623"])
        self.assertEqual(sum(groups[k]["words"] for k in ("orphanBoot", "oldManual")), 147)

    def test_every_csv_row_accounted_for(self):
        with (ASSETS / "networks.csv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        groups = self.result["groups"]
        self.assertEqual(len(rows), sum(x["networks"] for x in groups.values()))
        for k, x in groups.items():
            matches = [r for r in rows if r["Оценка"] == REVIEW[k]]
            self.assertEqual(sorted(r["Сеть"] for r in matches), x["ids"])
            self.assertEqual(sum(int(r["Слов"]) for r in matches), x["words"])


if __name__ == "__main__":
    unittest.main()
