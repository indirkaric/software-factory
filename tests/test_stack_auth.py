"""stack.py (which apps a run needs, their own databases, the run's compose project) and auth.py
(the four ways to authenticate as a test user).

Run: python3 -m unittest discover -s tests
"""

import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit/factory/bin"))
import auth  # noqa: E402
import stack  # noqa: E402

HOSTS = {"db": "db", "database.factory.local": "db", "mongodb": "mongodb"}

SKELETON_YAML = """server:
  port: 50001
spring:
  application:
    name: invoice
database:
  name: invoice
  readwrite:
    url: jdbc:postgresql://database.factory.local:5432/invoice
    username: invoice_app
    password: invoice_app
  readonly:
    url: jdbc:postgresql://database.factory.local:5432/invoice
    username: invoice_app
client:
  identity:
    base-uri: "http://identity.factory.local:50002/identity/"
"""


class Isolation(unittest.TestCase):
    def ctx(self, files):
        d = Path(tempfile.mkdtemp())
        for rel, text in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text)
        return d

    def test_skeleton_yaml_gets_its_own_database_through_spring_application_json(self):
        ctx = self.ctx({"src/main/resources/application.yaml": SKELETON_YAML})
        env, dbs = stack.isolate({"environment": {}}, ctx, "007-x", HOSTS, java=True)
        props = json.loads(env["SPRING_APPLICATION_JSON"])
        want = "jdbc:postgresql://database.factory.local:5432/sfv_invoice_007_x"
        self.assertEqual({"database.readwrite.url": want, "database.readonly.url": want}, props)
        self.assertEqual([{"kind": "postgres", "service": "db", "db": "invoice", "user": "invoice_app",
                           "name": "sfv_invoice_007_x"}], dbs)

    def test_compose_environment_and_placeholders(self):
        ctx = self.ctx({"src/main/resources/application.yml":
                        "spring:\n  datasource:\n    url: ${DB_URL:jdbc:postgresql://db:5432/relay}\n"})
        defn = {"environment": {"SPRING_DATASOURCE_URL": "jdbc:postgresql://db:5432/msg",
                                "SPRING_DATASOURCE_USERNAME": "msg_app", "OTHER": "http://db-proxy:1/x"}}
        env, dbs = stack.isolate(defn, ctx, "12", HOSTS, java=True)
        self.assertEqual("jdbc:postgresql://db:5432/sfv_msg_12", env["SPRING_DATASOURCE_URL"])
        self.assertEqual("jdbc:postgresql://db:5432/sfv_relay_12", env["DB_URL"])
        self.assertNotIn("OTHER", env)
        self.assertEqual({"msg": "msg_app", "relay": None}, {d["db"]: d["user"] for d in dbs})

    def test_python_settings_default_and_mongo_auth_source(self):
        ctx = self.ctx({"app/config.py": 'class S(BaseSettings):\n    model_config = SettingsConfigDict('
                        'env_prefix="PRICING_")\n    database_url: str = "postgresql+asyncpg://p:p@db:5432/pricing"\n'})
        defn = {"environment": {"MONGO_URI": "mongodb://shop_app:pw@mongodb:27017/shop"}}
        env, dbs = stack.isolate(defn, ctx, "3", HOSTS, java=False)
        self.assertEqual("postgresql+asyncpg://p:p@db:5432/sfv_pricing_3", env["PRICING_DATABASE_URL"])
        self.assertEqual("mongodb://shop_app:pw@mongodb:27017/sfv_shop_3?authSource=shop", env["MONGO_URI"])
        self.assertNotIn("SPRING_APPLICATION_JSON", env)
        self.assertEqual({"postgres", "mongo"}, {d["kind"] for d in dbs})

    def test_a_database_outside_the_stack_is_left_alone(self):
        env, dbs = stack.isolate({"environment": {"URL": "jdbc:postgresql://prod.example.com/x"}}, None, "1", HOSTS, True)
        self.assertEqual(({}, []), (env, dbs))


def app(context):
    return {"build": {"context": context, "dockerfile": "Dockerfile"}}


class WhichApps(unittest.TestCase):
    ROOT = Path("/repo")
    CFG = {"services": {"db": {"image": "postgres:16"}, "message-api": app("/repo/message-api"),
                        "link-service": app("/repo/link-service"), "gateway": {
                            "build": {"context": "/repo", "dockerfile": "gateway/Dockerfile"}}}}

    def test_a_module_change_picks_its_service(self):
        self.assertEqual(["link-service"], stack.changed_apps(self.CFG, self.ROOT, ["link-service/src/A.java", "README.md"]))
        self.assertEqual(["gateway"], stack.changed_apps(self.CFG, self.ROOT, ["gateway/src/G.java"]))

    def test_a_shared_change_or_docs_only_boot_everything(self):
        every = ["gateway", "link-service", "message-api"]
        self.assertEqual(every, stack.changed_apps(self.CFG, self.ROOT, ["pom.xml"]))
        self.assertEqual(every, stack.changed_apps(self.CFG, self.ROOT, ["docs/x.md", "docker-compose.yml"]))

    def test_callers_and_callees_from_configuration(self):
        al = {"a": ["a", "a.factory.local"], "b": ["b"], "c": ["c"], "d": ["d"]}
        texts = {"a": '{"B_URL": "http://b:8080"}', "b": "url: http://c:9000/x", "c": "", "d": "base-uri: http://a.factory.local:1/"}
        self.assertEqual(["d"], stack.callers_of(["a"], texts, al))
        self.assertEqual(["b", "c"], stack.callees_of(["a"], texts, al))
        self.assertEqual(set(), stack.mentions("http://bb:1 abc", {"b": ["b"]}))

    def test_run_project_keeps_the_block_and_moves_it_to_the_run(self):
        a = {"name": "api", "def": {"environment": {"X": "1"}, "healthcheck": {"test": ["CMD", "true"]},
                                    "depends_on": {"db": {}, "worker": {}}, "container_name": "fixed",
                                    "volumes": [{"type": "volume", "source": "data", "target": "/d"},
                                                {"type": "bind", "source": "/c", "target": "/c"}]},
             "image": "sfv/api:t", "task": "t", "sha": "abc", "context": Path("/wt/api"), "dockerfile": "Dockerfile",
             "env": {"Y": "2"}, "port": 51000, "container_port": 8080, "aliases": ["api", "api.local"]}
        w = {"name": "worker", "def": {}, "image": "sfv/worker:t", "task": "t", "sha": "abc", "context": Path("/wt/w"),
             "dockerfile": "Dockerfile", "env": {}, "port": 51001, "container_port": 8000, "aliases": ["worker"]}
        p = stack.run_project([a, w], "sfv-t")
        s = p["services"]["api"]
        self.assertEqual(["51000:8080"], s["ports"])
        self.assertEqual({"X": "1", "Y": "2"}, s["environment"])
        self.assertEqual({"worker": {"condition": "service_started"}}, s["depends_on"])
        self.assertEqual({"run": {"aliases": ["api", "api.local"]}}, s["networks"])
        self.assertEqual([{"type": "bind", "source": "/c", "target": "/c"}], s["volumes"])
        self.assertNotIn("container_name", s)
        self.assertEqual("abc", s["build"]["args"]["GIT_SHA"])
        self.assertEqual({"run": {"name": "sfv-t", "external": True}}, p["networks"])


class Login(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ok = body == {"email": "admin@relay.test", "password": "s3cret"}
        self.send_response(200 if ok else 401)
        self.end_headers()
        if ok:
            self.wfile.write(json.dumps({"data": {"token": "T0K"}}).encode())

    def log_message(self, *a):
        pass


class Auth(unittest.TestCase):
    def test_token_endpoint_with_users_from_the_env(self):
        server = HTTPServer(("127.0.0.1", 0), Login)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        v = {"auth": {"provider": "token-endpoint", "service": "identity-service", "path": "/v1/auth/token",
                      "body": {"email": "{username}", "password": "{password}"}, "token_field": "data.token",
                      "users": {"admin": {"username": "admin@relay.test", "password": "env:ADMIN_PW"}}}}
        url = lambda svc: f"http://127.0.0.1:{server.server_port}"
        self.assertEqual([], auth.problems(v))
        self.assertEqual("Authorization: Bearer T0K", auth.header(v, "admin", {"ADMIN_PW": "s3cret"}, url))
        with self.assertRaisesRegex(auth.AuthError, "answered 401"):
            auth.token(v, "admin", {"ADMIN_PW": "wrong"}, url)
        with self.assertRaisesRegex(auth.AuthError, "no test user for role basic"):
            auth.token(v, "basic", {}, url)

    def test_api_key_and_none(self):
        v = {"auth": {"provider": "api-key", "header": "X-Key", "users": {"admin": {"key": "env:K"}}}}
        self.assertEqual("X-Key: abc", auth.header(v, "admin", {"K": "abc"}, None))
        self.assertEqual("X-Factory-Check: user", auth.header({"auth": {"provider": "none"}}, "user", {}, None))

    def test_keycloak_keeps_the_old_settings(self):
        v = {"realm": "factory", "client_id": "factory-app"}
        with mock.patch.object(auth, "post", return_value={"access_token": "kc"}) as post:
            self.assertEqual("Authorization: Bearer kc", auth.header(v, "manager", {"AUTH_PORT": "8081"}, None))
        url, data, _ = post.call_args.args
        self.assertEqual("http://localhost:8081/realms/factory/protocol/openid-connect/token", url)
        self.assertIn(b"username=manager&password=manager", data)
        self.assertEqual(["admin", "manager", "user", "basic"], auth.roles(v))

    def test_problems(self):
        self.assertIn("one of", auth.problems({"auth": {"provider": "saml"}})[0])
        self.assertIn("needs `users`", auth.problems({"auth": {"provider": "api-key"}})[0])
        self.assertIn("needs `url`", auth.problems({"auth": {"provider": "token-endpoint", "users": {"a": {}}}})[0])


if __name__ == "__main__":
    unittest.main()
