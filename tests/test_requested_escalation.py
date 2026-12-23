"""Issue #35: the approver doesn't escalate what the issue already decided. An ESCALATE whose
only REASONS are changes intake.md's REQUESTS lists is refused once and the approver asked
again; any other reason, a missing REASONS line or a second ESCALATE goes to the human."""

import unittest

from test_job_next import NextCase, SPEC

INTAKE = ("DECISION: ACCEPT\nRISK: high\nSURFACES: api, db, security\nTABLES: user\n"
          "REQUESTS: schema-change, authorization-change\nRESCOPED: no\n\n## Not built here\nnone\n")


class RequestedEscalationTest(NextCase):
    def approve_job(self):
        job = self.new_job(stage="approve", pr=7)
        self.write(job, "intake.md", INTAKE)
        self.write(job, "spec.md", SPEC)
        out = self.next()
        self.assertIn("sf-approver", " ".join(self.lines(out, "SPAWN")))
        return job

    def decide(self, job, text):
        self.later(self.write(job, "decision.md", text))
        return self.next()

    def test_requested_only_escalation_is_refused_once(self):
        job = self.approve_job()
        out = self.decide(job, "ESCALATE\nREASONS: schema-change, authorization-change\n\n## Why\nhard rule\n")
        self.assertEqual("approve", self.saved(job)["stage"])
        self.assertIn("was refused", self.lines(out, "PROMPT")[0])
        d = self.job.job_dir(job["id"])
        self.assertTrue((d / "decision-refused-1.md").exists())
        self.assertFalse((d / "decision.md").exists())
        self.decide(job, "ESCALATE\nREASONS: schema-change\n\n## Why\nstill\n")
        self.assertEqual("needs-human", self.saved(job)["stage"])

    def test_refused_then_approved(self):
        job = self.approve_job()
        self.decide(job, "ESCALATE\nREASONS: schema-change\n\n## Why\nhard rule\n")
        self.decide(job, "APPROVE\nREASONS: none\n\n## Why\nrequested by the issue\n")
        self.assertEqual(self.head(job), self.saved(job).get("approved"))

    def test_an_unrequested_reason_escalates(self):
        job = self.approve_job()
        self.decide(job, "ESCALATE\nREASONS: schema-change, security\n\n## Why\nmanager gains admin\n")
        self.assertEqual("needs-human", self.saved(job)["stage"])

    def test_a_reason_intake_did_not_request_escalates(self):
        job = self.approve_job()
        self.decide(job, "ESCALATE\nREASONS: api-change\n\n## Why\nbreaks callers\n")
        self.assertEqual("needs-human", self.saved(job)["stage"])

    def test_no_reasons_line_escalates(self):
        job = self.approve_job()
        self.decide(job, "ESCALATE\n\n## Why\nold format\n")
        self.assertEqual("needs-human", self.saved(job)["stage"])

    def test_requested_only(self):
        d = self.job.job_dir(self.new_job(stage="approve", pr=7)["id"])
        (d / "intake.md").write_text(INTAKE)
        (d / "decision.md").write_text("ESCALATE\nREASONS: `schema-change`\n\n")
        self.assertEqual(["schema-change"], self.job.requested_only(d))
        (d / "decision.md").write_text("ESCALATE\nREASONS: none\n\n")
        self.assertIsNone(self.job.requested_only(d))


if __name__ == "__main__":
    unittest.main()
