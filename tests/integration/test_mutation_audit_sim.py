"""Optional real simulator controls for the signed-adder mutation fixtures."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.ablation_judge import gold_source, render_testbench
from scripts.mutation_audit import audit


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mutation_audit"
MUTANTS = [FIXTURES / f"{name}.sv" for name in
           ("wrap", "positive_limit", "negative_limit")]
IVERILOG = os.environ.get("FODEX_TEST_IVERILOG") or shutil.which("iverilog")
VVP = os.environ.get("FODEX_TEST_VVP") or shutil.which("vvp")
IVL_LIB = os.environ.get("FODEX_TEST_IVL_LIB")
VIVADO = os.environ.get("FODEX_TEST_VIVADO_ROOT")


@unittest.skipUnless(IVERILOG and VVP, "Icarus Verilog is optional")
class MutationAuditIcarusTests(unittest.TestCase):
    def test_frozen_bench_kills_three_faults(self):
        with tempfile.TemporaryDirectory(prefix="fodex-mutation-icarus-") as temp:
            root = Path(temp)
            reference = (FIXTURES / "reference.sv").read_text()
            interface = (FIXTURES / "interface.txt").read_text()
            gold = root / "gold.sv"
            gold.write_text(gold_source(reference))
            bench = root / "judge_tb.sv"
            bench.write_text(render_testbench("signed_adder", interface, reference,
                                               exhaustive_input_bits=16))
            for source in [gold, *MUTANTS]:
                with self.subTest(source=source.stem):
                    executable = root / f"{source.stem}.vvp"
                    compiler = [IVERILOG, "-g2012"]
                    runtime = [VVP]
                    if IVL_LIB:
                        compiler.extend(["-B", IVL_LIB])
                        runtime.extend(["-M", IVL_LIB])
                    compile_result = subprocess.run(
                        [*compiler, "-s", "FodexJudgeTb", "-o", str(executable),
                         str(source), str(bench)], capture_output=True, text=True, timeout=60)
                    self.assertEqual(compile_result.returncode, 0, compile_result.stderr)
                    result = subprocess.run([*runtime, str(executable)],
                                            capture_output=True, text=True, timeout=60)
                    output = result.stdout + result.stderr
                    self.assertIn("Checks: 67586", output)
                    if source == gold:
                        self.assertEqual(result.returncode, 0)
                        self.assertIn("Mismatches: 0", output)
                        self.assertIn("FODEX_TB_PASS", output)
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertRegex(output, r"Mismatches: [1-9][0-9]*")
                        self.assertIn("differential mismatch", output)
                        self.assertNotIn("FODEX_TB_PASS", output)


@unittest.skipUnless(VIVADO, "Set FODEX_TEST_VIVADO_ROOT to execute native audit")
class MutationAuditVivadoTests(unittest.TestCase):
    def test_audit_reports_all_three_kills(self):
        with tempfile.TemporaryDirectory(prefix="fodex-mutation-vivado-") as temp:
            report = audit(interface=FIXTURES / "interface.txt",
                           reference=FIXTURES / "reference.sv", mutants=MUTANTS,
                           output=Path(temp) / "audit", task_id="signed_adder",
                           vivado_root=Path(VIVADO),
                           part=os.environ.get("FODEX_TEST_VIVADO_PART", "xczu3eg-sbva484-1-e"),
                           version="2026.1", exhaustive_input_bits=16,
                           timeout=float(os.environ.get("FODEX_TEST_VIVADO_TIMEOUT", "180")))
            self.assertEqual(report["status"], "complete")
            self.assertEqual(report["counts"], {"killed": 3, "survived": 0, "inconclusive": 0})
            self.assertEqual(report["mutation_score"], 1.0)
