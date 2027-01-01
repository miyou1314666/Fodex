"""Test mutation evidence policy without starting live EDA tools."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.ablation_judge import render_testbench, sha256_file
from scripts.mutation_audit import audit, classify


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mutation_audit"


class MutationAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.log = self.root / "simulation.log"
        self.log.write_text("FODEX_CHECK task=adder cycle=1 dut=80 ref=7f\n"
                            "Mismatches: 1\nChecks: 32\nFATAL: differential mismatch\n")

    def report(self, *, rtl="r", tb="t", outcome="killed"):
        stages = [{"name": name, "success": True}
                  for name in ("preflight", "compile", "elaborate")]
        log = self.root / "gold-sim.log" if outcome == "survived" else self.log
        if outcome == "survived":
            log.write_text("Mismatches: 0\nChecks: 32\nFODEX_TB_PASS\n")
        simulate = {"name": "simulate", "success": outcome == "survived",
                    "marker_found": outcome == "survived", "log": str(log),
                    "timed_out": False, "returncode": 0 if outcome == "survived" else 1}
        stages.append(simulate)
        return {"status": "passed" if outcome == "survived" else "failed",
                "part": "part", "vivado_version": "2026.1", "stages": stages,
                "inputs": [{"role": "rtl", "sha256": rtl},
                           {"role": "tb", "sha256": tb}]}

    def verdict(self, report):
        return classify(report, rtl_hash="r", tb_hash="t", version="2026.1", part="part")

    def test_only_confirmed_mismatch_is_a_kill(self):
        self.assertEqual(self.verdict(self.report()), "killed")
        self.assertEqual(self.verdict(self.report(outcome="survived")), "survived")
        self.log.write_text("FATAL: tool crash\n")
        self.assertEqual(self.verdict(self.report()), "inconclusive")

    def test_partial_or_conflicting_summary_is_inconclusive(self):
        original = self.log.read_text()
        for content in (
            original.replace("Checks: 32", "Checks: 0"),
            original.replace("Checks: 32", "Checks: 1\nChecks: 32"),
            original.replace("Checks: 32", "Checks: 3"),
            original.replace("Mismatches: 1", "Mismatches: 33"),
            original + "FODEX_TB_PASS\n",
        ):
            with self.subTest(content=content):
                self.log.write_text(content)
                self.assertEqual(classify(self.report(), rtl_hash="r", tb_hash="t",
                                          version="2026.1", part="part", expected_checks=32),
                                 "inconclusive")

    def test_synthesis_license_failure_does_not_erase_simulation_pass(self):
        report = self.report(outcome="survived")
        report["status"] = "failed"
        report["stages"].append({"name": "synthesize", "success": False,
                                  "log": str(self.root / "license.log")})
        (self.root / "license.log").write_text("ERROR: License checkout failed")
        self.assertEqual(self.verdict(report), "survived")

    def test_duplicate_source_rejected_before_running_tools(self):
        dupe = self.root / "copied_wrap.sv"
        dupe.write_bytes((FIXTURES / "wrap.sv").read_bytes())
        with patch("scripts.mutation_audit.run_flow") as flow:
            with self.assertRaisesRegex(ValueError, "Duplicate mutant source"):
                audit(interface=FIXTURES / "interface.txt", reference=FIXTURES / "reference.sv",
                      mutants=[FIXTURES / "wrap.sv", dupe], output=self.root / "out",
                      task_id="adder", vivado_root=self.root, part="part", version="2026.1")
            flow.assert_not_called()

    def test_timeout_and_compile_failure_are_not_kills(self):
        report = self.report()
        report["stages"][-1]["timed_out"] = True
        self.assertEqual(self.verdict(report), "inconclusive")
        report = self.report()
        report["stages"][1]["success"] = False
        self.assertEqual(self.verdict(report), "inconclusive")

    def test_wrong_hash_version_or_part_is_inconclusive(self):
        for key, value in (("part", "wrong"), ("vivado_version", "2025.1"),
                           ("status", "running"), ("inputs", [])):
            report = self.report()
            report[key] = value
            with self.subTest(key=key):
                self.assertEqual(self.verdict(report), "inconclusive")
        self.assertEqual(self.verdict(self.report(rtl="wrong")), "inconclusive")

    def test_exhaustive_bound_is_opt_in_and_bounded(self):
        interface = (FIXTURES / "interface.txt").read_text()
        reference = (FIXTURES / "reference.sv").read_text()
        default = render_testbench("adder", interface, reference)
        exhaustive = render_testbench("adder", interface, reference, exhaustive_input_bits=16)
        self.assertNotIn("i < 65536", default)
        self.assertIn("i < 65536", exhaustive)
        self.assertIn("{a, b} = i;", exhaustive)
        with self.assertRaises(ValueError):
            render_testbench("adder", interface, reference, exhaustive_input_bits=17)

    def run_audit(self, outcomes):
        hashes = []
        def fake_flow(**kwargs):
            rtl_hash = sha256_file(kwargs["rtl"][0])
            tb_hash = sha256_file(kwargs["testbench"][0])
            hashes.append(tb_hash)
            outcome = outcomes[len(hashes) - 1]
            report = self.report(rtl=rtl_hash, tb=tb_hash,
                                 outcome="survived" if outcome == "survived" else "killed")
            if outcome == "inconclusive":
                report["stages"][-1]["timed_out"] = True
            return report

        with patch("scripts.mutation_audit.run_flow", side_effect=fake_flow):
            result = audit(interface=FIXTURES / "interface.txt", reference=FIXTURES / "reference.sv",
                           mutants=[FIXTURES / "wrap.sv", FIXTURES / "positive_limit.sv"],
                           output=self.root / "out", task_id="adder", vivado_root=self.root,
                           part="part", version="2026.1")
        self.assertEqual(len(set(hashes)), 1)
        self.assertEqual(result, json.loads((self.root / "out" / "mutation-audit.json").read_text()))
        return result, len(hashes)

    def test_gold_gate_stops_mutants(self):
        result, calls = self.run_audit(["killed"])
        self.assertEqual(calls, 1)
        self.assertEqual(result["status"], "gold_failed")
        self.assertIsNone(result["mutation_score"])

    def test_complete_audit_retains_survivor_and_score(self):
        result, calls = self.run_audit(["survived", "killed", "survived"])
        self.assertEqual(calls, 3)
        self.assertEqual(result["counts"], {"killed": 1, "survived": 1, "inconclusive": 0})
        self.assertEqual(result["mutation_score"], 0.5)
        self.assertEqual(result["gold"]["checks"], 32)
        self.assertEqual(result["mutants"][0]["mismatches"], 1)

    def test_inconclusive_audit_does_not_inflate_score(self):
        result, calls = self.run_audit(["survived", "killed", "inconclusive"])
        self.assertEqual(calls, 3)
        self.assertEqual(result["counts"]["inconclusive"], 1)
        self.assertIsNone(result["mutation_score"])


if __name__ == "__main__":
    unittest.main()
