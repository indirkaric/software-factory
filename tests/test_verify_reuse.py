"""verify (#31): an unchanged caller/callee runs the stack's own image when nothing that builds it
changed since that image's revision; the stack's Kafka-consuming twin of a run app is found to be
stopped. No containers run: the stack lookups are mocked."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_verify_preflight import load_verify


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo), *args],
                          check=True, capture_output=True, text=True).stdout.strip()


class ReuseStackImageTest(unittest.TestCase):
    def setUp(self):
        self.v = load_verify()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        git(self.repo, "init", "-q")
        for d in ("api", "worker", "common"):
            (self.repo / d).mkdir()
            (self.repo / d / "Dockerfile").write_text("FROM x\n")
        (self.repo / "README.md").write_text("r\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "base")
        self.rev = git(self.repo, "rev-parse", "HEAD")
        self.cfg = {"services": {n: {"build": {"context": ".", "dockerfile": f"{n}/Dockerfile"}, "ports": ["80"]}
                                 for n in ("api", "worker")}}

    def change(self, path):
        f = self.repo / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("changed\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", path)

    def reuse(self, name):
        with mock.patch.object(self.v, "stack_image", return_value=("sha256:img", self.rev)):
            return self.v.reusable_image(name, self.repo, self.cfg)

    def test_another_apps_change_and_docs_reuse_the_image(self):
        self.change("api/src/A.java")
        self.change("docs/notes.md")
        self.assertEqual(("sha256:img", self.rev), self.reuse("worker"))

    def test_own_change_or_a_shared_module_builds_it(self):
        self.change("worker/src/W.java")
        self.assertIsNone(self.reuse("worker"))

    def test_a_shared_module_builds_everything(self):
        self.change("common/src/C.java")
        self.assertIsNone(self.reuse("worker"))

    def test_no_stack_image_builds_it(self):
        with mock.patch.object(self.v, "stack_image", return_value=(None, "")):
            self.assertIsNone(self.v.reusable_image("worker", self.repo, self.cfg))

    def test_a_reused_app_has_no_build_in_the_run(self):
        import stack
        app = {"name": "worker", "def": self.cfg["services"]["worker"], "context": self.repo, "dockerfile": "Dockerfile",
               "image": "sha256:img", "task": "t", "sha": self.rev, "reuse": "sha256:img", "port": 51001,
               "container_port": 80, "aliases": ["worker"]}
        self.assertNotIn("build", stack.run_service(app, {"worker": app}, "net"))


class KafkaTwinTest(unittest.TestCase):
    def test_only_kafka_consumers_with_a_running_stack_twin(self):
        v = load_verify()
        apps = [{"name": "dispatcher", "def": {"environment": {"SPRING_KAFKA_BOOTSTRAP_SERVERS": "kafka:9092"}}, "context": None},
                {"name": "api", "def": {"environment": {"DB": "db"}}, "context": None}]
        with mock.patch.object(v, "stack_containers", return_value=["cid1"]), \
                mock.patch.object(v, "stack_project", return_value="relay"):
            self.assertEqual({"dispatcher": ["cid1"]}, v.kafka_twins(apps))
        with mock.patch.dict(v.VCFG, {"stop_stack_twins": "never"}):
            self.assertEqual({}, v.kafka_twins(apps))


if __name__ == "__main__":
    unittest.main()
