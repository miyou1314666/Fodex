# Local mutation adequacy audit

Fodex already validates specifications with an independent differential judge in
`ablation_judge`. A passing reference does not establish that a testbench can
reject incorrect candidates. This optional developer diagnostic measures the
ability of the same frozen bench to reject reviewed functional mutants.

The audit is not a new official competition judge. It does not invoke the LLM,
change model ranking, alter the default ablation stimulus, or touch the frozen
competition branch. The existing Vivado flow owns tool execution; the diagnostic
only freezes inputs, interprets evidence, and summarizes outcomes.

## Run with Vivado

From the repository root, with a valid Vivado 2026.1 installation and target part:

```bash
python -B -m scripts.mutation_audit \
  --interface tests/fixtures/mutation_audit/interface.txt \
  --reference tests/fixtures/mutation_audit/reference.sv \
  --mutant tests/fixtures/mutation_audit/wrap.sv \
  --mutant tests/fixtures/mutation_audit/positive_limit.sv \
  --mutant tests/fixtures/mutation_audit/negative_limit.sv \
  --task-id signed_adder --exhaustive-input-bits 16 \
  --vivado-root /path/to/Vivado/2026.1 --part xczu3eg-sbva484-1-e \
  --output /tmp/fodex-mutation-run --require-all-killed
```

Use a fresh output location outside the repository. Pass only trusted fixtures.
For a new task, supply the design interface with explicit ANSI ports, a verified
`ReferenceModule`, and reviewed faulty `TopModule` variants. The script copies
all HDL inputs before executing the reference or any mutant, reuses one bench,
and records source hashes, check/mismatch counts, and each flow's result file.
Byte-identical mutant files are rejected so they cannot inflate the score. The
default exhaustive budget is unchanged (12 bits); opt in to at most 16 bits
for small combinational blocks.
A sequential task still uses the original clocked stimulus. Do not use this
as a substitute for protocol-specific functional coverage or formal equivalence.

## Evidence policy

- **Killed:** native preflight/compile/elaboration pass, then a completed
  differential failure with an output mismatch and no pass marker.
- **Survived:** simulation passes with the expected marker and zero mismatches,
  regardless of later synthesis outcome. This may indicate a coverage hole or
  an equivalent mutant.
- **Inconclusive:** missing or mismatched hashes/version/part, license or tool
  failure, timeout, compilation error, or ambiguous simulation failure. These
  are not functional kills. Missing, repeated or inconsistent check summaries,
  or a mutant with a different number of checks from gold, are inconclusive.
  If any result is inconclusive, score is null.
- The reference must pass behavioral simulation before mutants are run. This
  compares the reference with a renamed copy of itself to validate the fixture;
  it does not prove the reference specification correct. The evidence is a
  functional diagnostic, not synthesis or timing sign-off.

For a complete run, mutation score is killed / (killed + survived). Review mutant
non-equivalence independently; a high score is not proof of general correctness.
`--require-all-killed` returns nonzero if a mutant survives; otherwise exit code
zero only means the audit completed, not that every mutant was killed.

## Checks

```bash
python -B -m unittest tests.unit.test_ablation_judge tests.unit.test_mutation_audit -v
python -B -m unittest tests.integration.test_mutation_audit_sim -v
python -B scripts/check_boundaries.py
```

The integration suite optionally checks the exact generated bench in Icarus
Verilog (requires `iverilog` and `vvp` on PATH). Native Vivado audit is opt-in via
`FODEX_TEST_VIVADO_ROOT`, using the existing part and timeout test environment
variables. Icarus checks HDL behavior only; they do not supply Vivado results,
competition scores, or evidence of native AMD GPU execution.

One local Icarus Verilog 12.0 run compiled all four designs and produced these
observations with the same bench (65,536 exhaustive vectors, 2,048 pseudorandom
vectors and two initial vectors):

| Candidate | Checks | Mismatches | Outcome |
| --- | ---: | ---: | --- |
| Golden reference | 67,586 | 0 | Pass |
| Wrap-around mutant | 67,586 | 16,871 | Rejected |
| Positive limit mutant | 67,586 | 8,354 | Rejected |
| Negative limit mutant | 67,586 | 8,517 | Rejected |

The random-stream implementation can vary by simulator; only the exhaustive
subset has fixed stimulus coverage across tools.

## Native Vivado confirmation

A second run used Vivado 2026.1 on Windows, target `xczu3eg-sbva484-1-e`,
with the same 16-bit exhaustive setting.

| Candidate | Checks | Mismatches | Functional verdict |
| --- | ---: | ---: | --- |
| Golden reference | 67,586 | 0 | Pass |
| Wrap-around mutant | 67,586 | 16,909 | Killed |
| Positive limit mutant | 67,586 | 8,389 | Killed |
| Negative limit mutant | 67,586 | 8,520 | Killed |

The actual mutation audit completed with exit code 0, 3 killed, 0 survived,
0 inconclusive, mutation score 1.0. All four designs passed preflight, compile,
and elaboration. The golden simulation passed. Its synthesis engine completed,
but the following artifact/report generation exceeded the 120-second stage
budget; no complete synthesis, implementation, timing or bitstream sign-off
is claimed. The mutation criterion is behavioral, so this does not turn the
golden functional result into a failure.

Native testbench SHA-256:
`26030822d2f7f2f403e943b95e696d07485e9008976972871b9702298cc0568d`.

The initial 23 focused unit tests passed; the Icarus integration test passed.
A follow-up audit hardened evidence parsing and rejected duplicate mutants.
All 26 focused tests passed, the stored four native simulation reports replayed
with identical verdicts and check counts, and all 30 default judge testbenches
were byte-identical to those generated by the unmodified development baseline.
The HDL and stimulus from the native run were not changed.
A broader Python unit run completed 1,250 tests with one failure
(`test_sigterm_during_model_request_exits_with_trace`), reproduced independently
on the unchanged development baseline in the same environment. The full
integration discovery was interrupted after pre-existing supervisor failures;
there is no claim that the full suite passes.
