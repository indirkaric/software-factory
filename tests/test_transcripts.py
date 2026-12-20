"""Reading subagent transcripts for cost: lines without a message must not break job next."""
import io
import json
import unittest

from factory_harness import load_job


class TranscriptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.job = load_job("job_transcripts")

    def test_prompt_text_without_message(self):
        self.assertEqual(self.job.prompt_text(json.dumps({"type": "summary"})), "")
        self.assertEqual(self.job.prompt_text("not json"), "")
        self.assertEqual(self.job.prompt_text(json.dumps({"message": "x"})), "")

    def test_prompt_text_with_message(self):
        line = json.dumps({"message": {"content": [{"type": "text", "text": "Job folder: /x/"}]}})
        self.assertEqual(self.job.prompt_text(line), "Job folder: /x/")

    def test_first_prompt_skips_leading_entries(self):
        lines = [{"type": "meta"}, {"message": {"content": "Job folder: /x/ go"}}, {"type": "assistant"}]
        f = io.StringIO("".join(json.dumps(l) + "\n" for l in lines))
        self.assertEqual(self.job.first_prompt(f), "Job folder: /x/ go")
        self.assertEqual(json.loads(f.readline())["type"], "assistant")

    def test_first_prompt_empty_file(self):
        self.assertEqual(self.job.first_prompt(io.StringIO("")), "")


if __name__ == "__main__":
    unittest.main()
