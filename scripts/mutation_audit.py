"""Measure a frozen local judge's ability to detect known functional RTL faults.

This developer-only diagnostic reuses the existing differential testbench and
Vivado flow. It does not call a model or change competition scores.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from agent.tools.vivado.flow import run_flow
from scripts.ablation_judge import (
    PASS_MARKER, TB_TOP, gold_source, level_from_report, render_testbench,
    sha256_file,
)


def simulation_evidence(report: dict) -> tuple[int, int, str] | None:
    """Read exactly one completed check summary from the simulation log."""
    stages = report.get("stages", [])
    simulations = [stage for stage in stages
                   if isinstance(stage, dict) and stage.get("name") == "simulate"]
    if len(simulations) != 1:
        return None
    try:
        log = Path(simulations[0]["log"]).read_text(encoding="utf-8", errors="replace")
    except (KeyError, OSError, TypeError):
        return None

    checks = re.findall(r"^Checks:[ \t]*([0-9]+)[ \t]*$", log, re.MULTILINE)
    mismatches = re.findall(r"^Mismatches:[ \t]*([0-9]+)[ \t]*$", log, re.MULTILINE)
    if len(checks) != 1 or len(mismatches) != 1:
        return None
    check_count, mismatch_count = int(checks[0]), int(mismatches[0])
    if check_count <= 0 or not 0 <= mismatch_count <= check_count:
        return None
    return check_count, mismatch_count, log


def classify(report: dict, *, rtl_hash: str, tb_hash: str,
             version: str, part: str, expected_checks: int | None = None) -> str:
    """Treat only a complete, hash-bound functional mismatch as a kill."""
    inputs = [(item.get("role"), item.get("sha256"))
              for item in report.get("inputs", []) if isinstance(item, dict)]
    if (report.get("status") not in {"passed", "passed_with_drc_findings", "failed"}
            or report.get("vivado_version") != version or report.get("part") != part
            or len(inputs) != 2 or ("rtl", rtl_hash) not in inputs
            or ("tb", tb_hash) not in inputs):
        return "inconclusive"

    stages = {stage["name"]: stage for stage in report.get("stages", [])
              if isinstance(stage, dict) and "name" in stage}
    if not all(stages.get(name, {}).get("success") is True
               for name in ("preflight", "compile", "elaborate")):
        return "inconclusive"

    simulation = stages.get("simulate", {})
    if simulation.get("timed_out") or simulation.get("cleanup_error"):
        return "inconclusive"
    evidence = simulation_evidence(report)
    if evidence is None:
        return "inconclusive"
    checks, mismatches, log = evidence
    if expected_checks is not None and checks != expected_checks:
        return "inconclusive"

    passed = PASS_MARKER in (line.strip() for line in log.splitlines())
    if (simulation.get("success") is True and simulation.get("marker_found") is True
            and simulation.get("returncode") == 0 and passed and mismatches == 0):
        # A later synthesis failure cannot invalidate completed behavioral evidence.
        return "survived"

    level, exclusion = level_from_report(report)
    if exclusion is not None or level != "L1" or simulation.get("success") is not False:
        return "inconclusive"
    if (mismatches > 0 and not passed and not simulation.get("marker_found")
            and re.search(r"^FODEX_CHECK task=", log, re.MULTILINE)
            and "differential mismatch" in log):
        return "killed"
    return "inconclusive"


def audit(*, interface: Path, reference: Path, mutants: list[Path],
          output: Path, task_id: str, vivado_root: Path, part: str,
          version: str, timeout: float = 180, exhaustive_input_bits: int = 12) -> dict:
    """Freeze inputs once, validate gold, then run every mutant on the same bench."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", task_id):
        raise ValueError("task_id must contain only letters, digits, '_' or '-'")
    if not mutants or len({path.stem.casefold() for path in mutants}) != len(mutants):
        raise ValueError("Provide one or more mutants with unique file stems")
    if not 0 < timeout <= 3600:
        raise ValueError("timeout must be positive and at most 3600 seconds")

    interface_text = interface.read_text(encoding="utf-8")
    reference_text = reference.read_text(encoding="utf-8")
    sources = [(path.stem, path.read_bytes()) for path in mutants]
    if len({source for _, source in sources}) != len(sources):
        raise ValueError("Duplicate mutant source would bias the mutation score")
    testbench_text = render_testbench(
        task_id, interface_text, reference_text,
        exhaustive_input_bits=exhaustive_input_bits)
    gold_text = gold_source(reference_text)

    # Refuse reuse of an existing output root, including older audit evidence.
    output = output.resolve()
    repo_root = Path(__file__).resolve().parents[1]
    if output == repo_root or repo_root in output.parents:
        raise ValueError("Audit output must be outside the source repository")
    output.mkdir(parents=True, exist_ok=False)
    frozen = output / "frozen"
    frozen.mkdir()
    bench = frozen / "judge_tb.sv"
    bench.write_text(testbench_text, encoding="utf-8")
    gold = frozen / "gold.sv"
    gold.write_text(gold_text, encoding="utf-8")
    (frozen / "interface.txt").write_text(interface_text, encoding="utf-8")
    (frozen / "reference.sv").write_text(reference_text, encoding="utf-8")

    mutant_dir = frozen / "mutants"
    mutant_dir.mkdir()
    frozen_mutants = []
    for name, source in sources:
        path = mutant_dir / f"{name}.sv"
        path.write_bytes(source)
        frozen_mutants.append(path)
    tb_hash = sha256_file(bench)

    def evaluate(path: Path, name: str,
                 expected_checks: int | None = None) -> tuple[dict, str]:
        rtl_hash = sha256_file(path)
        report = run_flow(
            rtl=[path], testbench=[bench], top="TopModule", tb_top=TB_TOP,
            part=part, vivado_root=vivado_root, timeout=timeout,
            total_timeout=min(timeout * 5, 3600), pass_marker=PASS_MARKER,
            required_version=version, scratch=output / "runs" / name)
        result = classify(report, rtl_hash=rtl_hash, tb_hash=tb_hash,
                          version=version, part=part, expected_checks=expected_checks)
        evidence = simulation_evidence(report)
        return {"name": name, "rtl_sha256": rtl_hash, "status": result,
                "checks": evidence[0] if evidence else None,
                "mismatches": evidence[1] if evidence else None,
                "result_file": report.get("result_file")}, result

    result = {"schema_version": 1, "task_id": task_id, "part": part,
              "vivado_version": version, "exhaustive_input_bits": exhaustive_input_bits,
              "testbench_sha256": tb_hash, "reference_sha256": sha256_file(frozen / "reference.sv"),
              "interface_sha256": sha256_file(frozen / "interface.txt"),
              "gold": None, "mutants": [], "mutation_score": None}

    def save() -> None:
        (output / "mutation-audit.json").write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8")

    result["gold"], gold_status = evaluate(gold, "gold")
    if gold_status != "survived":
        result["status"] = "gold_failed"
        save()
        return result

    for index, path in enumerate(frozen_mutants):
        row, _ = evaluate(path, f"mutant-{index:03d}", result["gold"]["checks"])
        row["name"] = path.stem
        result["mutants"].append(row)
        result["status"] = "partial"
        save()

    rows = result["mutants"]
    counts = {status: sum(row["status"] == status for row in rows)
              for status in ("killed", "survived", "inconclusive")}
    result["counts"] = counts
    result["status"] = "complete" if counts["inconclusive"] == 0 else "inconclusive"
    if result["status"] == "complete":
        result["mutation_score"] = counts["killed"] / len(rows)
    save()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--mutant", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--vivado-root", type=Path, required=True)
    parser.add_argument("--part", default="xczu3eg-sbva484-1-e")
    parser.add_argument("--version", default="2026.1")
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--exhaustive-input-bits", type=int, default=12)
    parser.add_argument("--require-all-killed", action="store_true",
                        help="Exit nonzero if any reviewed mutant survives")
    args = parser.parse_args(argv)
    result = audit(interface=args.interface, reference=args.reference,
                   mutants=args.mutant, output=args.output, task_id=args.task_id,
                   vivado_root=args.vivado_root, part=args.part, version=args.version,
                   timeout=args.timeout, exhaustive_input_bits=args.exhaustive_input_bits)
    print(json.dumps(result, indent=2))
    if result["status"] != "complete":
        return 1
    if args.require_all_killed and result["mutation_score"] != 1.0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
