"""The scenario matrix: spec.md's `### Scenarios`, refused before the build when incomplete, and the
verify report's `## Proof`, refused before approve and merge unless every scenario ran green."""

import unittest
from pathlib import Path

from factory_harness import FactoryCase

MATRIX = """# Replay

## Acceptance criteria
1. A replayed message moves from FAILED to SENT.
2. A second replay answers ALREADY_SENT.
3. Only an admin may replay.

## Local check
REQUIRES: none

### Scenarios
S1. [happy] SMTP down → FAILED, replay → SENT, mail in Mailpit → AC 1
   Trigger: `verify <job> fault mailpit stop`, POST /messages, then start it and replay.
S2. [edge] second replay → ALREADY_SENT → AC 2
S3. [auth] no token 401, user 403 on /admin/dlt/replay → AC 3
S4. [forbidden] SENT never goes back to FAILED → AC 1
EXEMPT: AC 9 — not a runtime behaviour

## Other services
none
"""


class Matrix(FactoryCase):
    def spec(self, text):
        path = self.tmp / "spec.md"
        path.write_text(text)
        return path

    def test_a_complete_matrix_passes(self):
        self.assertEqual(self.job.scenario_problems(self.spec(MATRIX)), [])
        rows = self.job.scenarios(self.spec(MATRIX))["rows"]
        self.assertEqual(sorted(rows), [1, 2, 3, 4])
        self.assertEqual((rows[1]["kind"], rows[1]["acs"]), ("happy", [1]))

    def test_no_matrix_is_refused(self):
        text = MATRIX.split("### Scenarios")[0] + "\n## Other services\nnone\n"
        self.assertIn("no `### Scenarios` matrix", self.job.scenario_problems(self.spec(text))[0])

    def test_an_ac_without_a_scenario_or_exempt_is_refused(self):
        text = MATRIX.replace("S3. [auth] no token 401, user 403 on /admin/dlt/replay → AC 3\n", "")
        self.assertIn("AC 3 has no scenario", " ".join(self.job.scenario_problems(self.spec(text))))
        text = text.replace("EXEMPT: AC 9", "EXEMPT: AC 3, 9")
        self.assertEqual(self.job.scenario_problems(self.spec(text)), [])

    def test_rows_need_a_kind_a_mapping_and_a_happy_path(self):
        text = MATRIX.replace("S1. [happy]", "S1. [nice]").replace("→ AC 2", "")
        problems = " ".join(self.job.scenario_problems(self.spec(text)))
        self.assertIn("S1 has no kind", problems)
        self.assertIn("S2 maps to no acceptance criterion", problems)
        self.assertIn("no `[happy]` scenario", problems)

    def test_a_shortcut_needs_its_reason(self):
        text = MATRIX.replace("S2. [edge] second replay → ALREADY_SENT → AC 2\n",
                              "S2. [edge] second replay → ALREADY_SENT → AC 2\n   SHORTCUT:\n")
        self.assertIn("SHORTCUT without the reason", " ".join(self.job.scenario_problems(self.spec(text))))

    def test_a_mapping_to_an_unknown_ac_is_refused(self):
        text = MATRIX.replace("→ AC 2", "→ AC 7")
        self.assertIn("S2 maps to AC 7", " ".join(self.job.scenario_problems(self.spec(text))))


class Proof(FactoryCase):
    def setUp(self):
        super().setUp()
        self.j = self.new_job(stage="verify", pr=7)
        self.write(self.j, "spec.md", MATRIX)
        self.members = [("svc", self.repo, self.j)]

    def proof(self, *blocks):
        return "\n".join(f"### {b}\n`GET /x` → `200`\n" for b in blocks)

    def test_every_scenario_green_passes(self):
        proof = self.proof("S1. replay (admin) ✅", "S2. again ✅", "S3. auth ✅", "S4. stays ✅", "A1. added ✅")
        self.assertEqual(self.job.proof_problems(proof, self.members), [])

    def test_a_missing_or_red_scenario_is_refused(self):
        proof = self.proof("S1. replay ✅", "S2. again ❌", "S3. auth ✅")
        problems = " ".join(self.job.proof_problems(proof, self.members))
        self.assertIn("1 proof block(s) are ❌", problems)
        self.assertIn("no `### S4.` block", problems)

    def test_an_unjustified_shortcut_is_refused(self):
        proof = self.proof("S1. ✅", "S2. ✅", "S3. ✅", "S4. ✅").replace(
            "### S2. ✅\n", "### S2. ✅\nSHORTCUT: published SENT by hand\n")
        self.assertIn("shortcut the spec doesn't justify", " ".join(self.job.proof_problems(proof, self.members)))

    def test_a_task_names_the_service_of_each_block(self):
        other = self.new_job(stage="verify", pr=8, job_id="002-other")
        self.write(other, "spec.md", MATRIX)
        members = [("mail", self.repo, self.j), ("api", self.repo, other)]
        proof = self.proof(*[f"{s} S{k}. ✅" for s in ("mail", "api") for k in (1, 2, 3, 4)])
        self.assertEqual(self.job.proof_problems(proof, members), [])
        self.assertIn("no `### api S4.` block",
                      " ".join(self.job.proof_problems(proof.replace("### api S4.", "### S4."), members)))

    def test_an_old_spec_is_proven_step_by_step(self):
        self.write(self.j, "spec.md", "# Old\n\n## Local check\n1. GET /x\n2. GET /y\n")
        self.assertEqual(self.job.proof_problems(self.proof("1. x ✅", "2. y ✅"), self.members), [])
        self.assertTrue(self.job.proof_problems(self.proof("1. x ✅"), self.members))

    def test_verify_to_approve_refuses_an_incomplete_matrix(self):
        head = self.head(self.j)
        self.write(self.j, "round-1/verify.md", f"VERIFY: PASS\nCOMMIT: {head}\n\n## Proof\n"
                   + self.proof("S1. ✅", "S2. ✅", "S3. ✅"))
        self.assertIn("no `### S4.` block", self.refused(self.j, "approve"))
        self.write(self.j, "round-1/verify.md", f"VERIFY: PASS\nCOMMIT: {head}\n\n## Proof\n"
                   + self.proof("S1. ✅", "S2. ✅", "S3. ✅", "S4. ✅"))
        self.assertEqual("approve", self.advance(self.j, "approve")["stage"])

    def test_skip_never_reaches_approve(self):
        self.write(self.j, "round-1/verify.md", f"VERIFY: SKIP\nCOMMIT: {self.head(self.j)}\nFAULT: environment\n"
                   "NEEDS: docker\n\n## Why\nno docker\n")
        self.assertIn("not PASS", self.refused(self.j, "approve"))


if __name__ == "__main__":
    unittest.main()
