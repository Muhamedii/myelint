"""End-to-end tests. Run:  python -m unittest discover -s tests -v

No network and no Claude account needed: remote services are replaced by a local stub
server, and the engine by tests/fake_claude.py, which speaks the same stdin/JSON protocol.
"""
import contextlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
TMP = Path(tempfile.mkdtemp(prefix="myelint-test-"))
os.environ.update(MYELINT_HOME=str(TMP / "home"), GIT_CONFIG_GLOBAL=os.devnull,
                  MYELINT_GITHUB_TOKEN="t", MYELINT_JIRA_TOKEN="t", MYELINT_AZURE_PAT="t")
os.environ.pop("MYELINT_ENGINE", None)

import make_sample  # noqa: E402
from myelint import adr, check, cli, config, discover, engine, radar, senses, server, sleep, ui  # noqa: E402
from myelint import store as st  # noqa: E402
from myelint.graph import Graph  # noqa: E402

NOW = st.now()
SEEN = []

# A made-up key in the shape of a real one, for the redaction tests. Split so secret scanners do not flag it.
FAKE_KEY = "sk_" + "live_" + "4eC39HqLyjWDarjtT1zdp7dc"


class Stub(BaseHTTPRequestHandler):
    """Pretends to be GitHub, Jira Cloud, Azure DevOps and screenpipe."""

    def log_message(self, *a):
        pass

    def reply(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        SEEN.append(self.path)
        p = self.path
        if p.startswith("/gh/repos/acme/library/pulls?"):
            return self.reply([{"number": 7, "title": "LOAN-127 Return batch size limit", "body": "Limits batches.",
                                "state": "closed", "merged_at": NOW, "closed_at": NOW, "created_at": NOW,
                                "updated_at": NOW, "user": {"login": "priya"}, "requested_reviewers": [],
                                "head": {"ref": "feature/LOAN-127-batch"}, "html_url": "http://x/pr/7"}])
        if p.startswith("/gh/repos/acme/library/pulls/7/reviews"):
            return self.reply([{"user": {"login": "tom"}, "state": "CHANGES_REQUESTED", "body": "Needs a security review."}])
        if p.startswith("/gh/repos/acme/library/pulls/7/comments"):
            return self.reply([{"user": {"login": "tom"}, "path": "src/Loans/Kiosk.ts", "body": "Validate the limit."}])
        if p.startswith("/jira/rest/api/3/search/jql"):
            return self.reply({"issues": [{"key": "LOAN-127", "fields": {
                "summary": "Return batch size limit", "status": {"name": "In Review"}, "updated": NOW,
                "assignee": {"displayName": "Priya Nair"}, "reporter": {"displayName": "Tom Becker"},
                "issuetype": {"name": "Story"}, "parent": {"key": "LOAN-100"},
                "description": {"type": "doc", "content": [{"type": "paragraph", "content": [
                    {"type": "text", "text": "Kiosk accepts batches."}]}]},
                "comment": {"comments": [{"author": {"displayName": "Aiko Mori"}, "body": {
                    "type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Test server allows 500."}]}]}}]}}}]})
        if p.startswith("/az/acme/Library/_apis/git/repositories/library/pullrequests"):
            return self.reply({"value": [{"pullRequestId": 31, "title": "Hourly reconciliation #88", "description": "Fixes AB#88",
                                          "status": "completed", "creationDate": NOW, "closedDate": NOW,
                                          "createdBy": {"displayName": "Aiko Mori", "uniqueName": "aiko@example.com"},
                                          "reviewers": [{"displayName": "Tom Becker"}],
                                          "sourceRefName": "refs/heads/recon"}]})
        if p.startswith("/az/acme/_apis/wit/workitems"):
            return self.reply({"value": [{"id": 88, "fields": {"System.Title": "Reconcile hourly", "System.State": "Active",
                                                              "System.WorkItemType": "Task", "System.ChangedDate": NOW,
                                                              "System.AssignedTo": {"displayName": "Aiko Mori"},
                                                              "System.Description": "<p>Run every hour</p>"}}]})
        if p.startswith("/sp/search"):
            if "offset=0" not in p:
                return self.reply({"data": []})
            return self.reply({"data": [
                {"type": "OCR", "content": {"text": "Tom: can we ship LOAN-127 on Friday?\nPriya: need the kiosk limit first",
                                            "timestamp": NOW, "app_name": "Microsoft Teams", "window_name": "Chat | Loans"}},
                {"type": "OCR", "content": {"text": "Tom: can we ship LOAN-127 on Friday?", "timestamp": NOW,
                                            "app_name": "Microsoft Teams", "window_name": "Chat | Loans"}},
                {"type": "OCR", "content": {"text": "master password", "timestamp": NOW, "app_name": "1Password", "window_name": "Vault"}},
                {"type": "Audio", "content": {"transcription": "We agreed to fail only the broken item in a batch.",
                                              "timestamp": NOW, "device_name": "MacBook Microphone"}}]})
        self.reply({"error": "unexpected " + p}, 404)

    def do_POST(self):
        SEEN.append(self.path)
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.startswith("/az/acme/Library/_apis/wit/wiql"):
            return self.reply({"workItems": [{"id": 88}]})
        self.reply({}, 404)


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stub = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        threading.Thread(target=cls.stub.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.stub.server_address[1]}"
        make_sample.main(str(TMP / "work"))
        (TMP / "home").mkdir(exist_ok=True)
        (TMP / "home" / "config.json").write_text(json.dumps(
            {"engine": {"command": [sys.executable, str(HERE / "fake_claude.py")],
                        "investigate": [sys.executable, str(HERE / "fake_claude.py")]},
             "sleep": {"investigate": 6}}))
        cls.rc = cli.main(["wake", str(TMP / "work"), "--yes", "--no-auto", "--no-claude", "--no-open"])

    @classmethod
    def tearDownClass(cls):
        cls.stub.shutdown()
        shutil.rmtree(TMP, ignore_errors=True)

    def setUp(self):
        self.cfg, self.store = config.load(), st.Store()

    def tearDown(self):
        self.store.close()

    def n(self, sql, args=()):
        return self.store.one(sql, args)["c"]

    def test_01_discovery(self):
        self.assertEqual(self.rc, 0)
        proj = self.cfg["projects"][0]
        self.assertEqual(proj["name"], "city-library")
        self.assertEqual(sorted(proj["ticket_keys"]), ["LIB", "LOAN"])
        self.assertIn("sam@example.com", self.cfg["me"]["emails"])

    def test_02_remote_parsing(self):
        self.assertEqual(discover.parse_remote("git@github.com:acme/library.git")["github"], "acme/library")
        self.assertEqual(discover.parse_remote("https://github.com/acme/library")["github"], "acme/library")
        az = discover.parse_remote("https://acme@dev.azure.com/acme/Library/_git/library")["azure"]
        self.assertEqual(az, {"org": "acme", "project": "Library", "repo": "library"})
        az = discover.parse_remote("git@ssh.dev.azure.com:v3/acme/Library/library")["azure"]
        self.assertEqual(az, {"org": "acme", "project": "Library", "repo": "library"})

    def test_03_graph_from_git(self):
        self.assertEqual(self.n("select count(*) c from signals where source='git'"), len(make_sample.STORY))
        self.assertTrue(self.store.one("select id from nodes where id='module:city-library/src/Loans'"))
        self.assertTrue(self.store.one("select id from nodes where id='ticket:LOAN-127'"))
        edge = self.store.one("select weight from edges where src='person:priya-nair' and "
                              "dst='module:city-library/src/Loans' and rel='works_on'")
        self.assertGreater(edge["weight"], 1)

    def test_04_sleep_via_engine(self):
        self.assertEqual(self.n("select count(*) c from engrams where kind!='prediction'"), 17)
        promise = self.store.one("select * from engrams where kind='promise'")
        self.assertIsNotNone(promise["due"])
        self.assertEqual(self.n("select count(*) c from signals where slept=0"), 0)
        for e in self.store.rows("select evidence from engrams"):  # every engram is backed by real signals
            for sig in json.loads(e["evidence"]):
                self.assertTrue(self.store.one("select n from signals where n=?", (sig,)))
        self.assertTrue(self.store.one("select id from nodes where type='concept' and label='Reconciliation'"))
        self.assertTrue(self.store.one("select 1 x from edges where rel='blocks'"))
        self.assertEqual(self.n("select count(*) c from instincts where status='active'"), 3)
        pulse = json.loads(self.store.one("select data from pulses")["data"])
        self.assertFalse(pulse["offline"])
        self.assertEqual(len(pulse["decisions"]), 2)
        self.assertLessEqual(len(pulse["plan"]), 3)
        # one prediction survives: it has evidence and a near date; the two bad ones are dropped
        self.assertEqual(len(pulse["predictions"]), 1)
        pred = self.store.one("select * from engrams where kind='prediction'")
        self.assertTrue(pred["due"] and pred["basis"].startswith("i"))
        self.assertTrue(self.store.one("select id from nodes where id=?", (f"prediction:{pred['id']}",)))
        self.assertTrue((config.home() / "profiles" / "city-library.md").exists())

    def test_05_unbacked_claims_are_dropped(self):
        batch = self.store.rows("select * from signals order by n limit 3")
        before = self.n("select count(*) c from engrams")
        out = {"engrams": [{"kind": "fact", "text": "An invented claim with no evidence at all.", "evidence": []},
                           {"kind": "fact", "text": "A claim citing a signal outside the batch.", "evidence": ["s99999"]}],
               "links": [{"from": "src/Loans", "to": "src/Api", "rel": "blocks", "evidence": []}]}
        self.assertEqual(sleep.merge(self.cfg, self.store, Graph(self.store, self.cfg), batch, out), [])
        self.assertEqual(self.n("select count(*) c from engrams"), before)

    def test_06_engine_json_extraction(self):
        self.assertEqual(engine.extract_json('Sure!\n```json\n{"a": {"b": "}"}}\n```\nDone.'), {"a": {"b": "}"}})
        with self.assertRaises(engine.EngineError):
            engine.extract_json("no json here")

    def test_07_remote_senses_against_stub(self):
        cfg = self.cfg
        cfg["projects"][0].update(github="acme/library", azure={"org": "acme", "project": "Library", "repo": "library"})
        cfg["senses"]["github"].update(enabled=True, api=self.base + "/gh")
        cfg["senses"]["jira"].update(enabled=True, base_url=self.base + "/jira", email="me@example.com")
        cfg["senses"]["azure_devops"].update(enabled=True, base_url=self.base + "/az")
        cfg["senses"]["screen"].update(enabled=True, url=self.base + "/sp")
        errors = []
        totals = senses.run(cfg, self.store, errors.append)
        self.assertEqual(errors, [])
        self.assertEqual(totals, {"git": 0, "github": 1, "jira": 1, "azure_devops": 2, "screen": 2})
        pr = self.store.one("select * from signals where source='github'")
        self.assertIn("Needs a security review", pr["body"])
        self.assertEqual(json.loads(pr["refs"])["reviewers"], ["tom"])
        self.assertEqual(json.loads(pr["refs"])["tickets"], ["LOAN-127"])
        jira = self.store.one("select * from signals where source='jira'")
        self.assertIn("Kiosk accepts batches", jira["body"])
        self.assertIn("Test server allows 500", jira["body"])
        chat = self.store.one("select * from signals where kind='screen'")
        self.assertEqual(chat["body"].count("can we ship LOAN-127"), 1)  # repeated screen lines folded
        self.assertEqual(self.n("select count(*) c from signals where body like '%master password%'"), 0)
        self.assertEqual(self.n("select count(*) c from signals where kind='meeting'"), 1)
        Graph(self.store, cfg).wire()
        self.assertTrue(self.store.one("select 1 x from edges where dst='ticket:LOAN-127' and rel='owns'"))
        self.assertTrue(self.store.one("select 1 x from edges where rel='reviews'"))
        self.assertTrue(self.store.one("select 1 x from edges where dst='ticket:LOAN-127' and rel='saw'"))
        self.assertTrue(self.store.one("select 1 x from edges where src='ticket:LOAN-127' and rel='child_of'"))

    def test_08_cortex_api_and_feedback(self):
        httpd = server.serve(0, block=False)
        url = f"http://127.0.0.1:{httpd.server_address[1]}"

        def call(path, body=None, headers=None):
            req = urllib.request.Request(url + path, data=json.dumps(body).encode() if body else None,
                                         headers=headers or {})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                with opener.open(req, timeout=10) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, None

        try:
            code, state = call("/api/state?span=month")
            self.assertEqual(code, 200)
            self.assertGreater(len(state["graph"]["nodes"]), 20)
            self.assertTrue(any(n["me"] for n in state["graph"]["nodes"]))
            code, node = call("/api/node?id=module:city-library/src/Loans")
            self.assertGreaterEqual(len(node["engrams"]), 5)
            self.assertTrue(node["signals"])
            self.assertEqual(call("/api/feedback", {"kind": "engram", "id": 1, "verdict": "rejected"})[0], 403)
            hdr = {"X-Myelint": "1", "Content-Type": "application/json"}
            risk = self.store.one("select id from engrams where kind='risk' limit 1")["id"]
            self.assertEqual(call("/api/feedback", {"kind": "engram", "id": risk, "verdict": "rejected"}, hdr)[0], 200)
            self.assertEqual(call("/api/feedback", {"kind": "instinct", "id": 1, "verdict": "confirmed"}, hdr)[0], 200)
            fresh = st.Store()
            self.assertIsNone(fresh.one("select id from nodes where id=?", (f"risk:{risk}",)))
            self.assertEqual(fresh.get("marks"), {"right": 1, "wrong": 1})
            fresh.close()
            code, ans = call("/api/recall", {"q": "why did the cache move to redis"}, hdr)
            self.assertIn("Redis", ans["answer"])
            self.assertEqual(ans["engrams"][0]["kind"], "decision")
        finally:
            httpd.shutdown()

    def test_12_learning_loop(self):
        """New work arrives: an open question gets closed, a prediction comes true, an instinct gains trust."""
        repo = self.cfg["projects"][0]["repo"]
        q = self.store.one("select * from engrams where kind='question' and text like '%fail the whole return batch%'")
        pred = self.store.one("select * from engrams where kind='prediction'")
        basis = int(pred["basis"][1:])
        before = self.store.one("select confidence,seen from instincts where id=?", (basis,))
        self.assertTrue(self.store.one("select id from nodes where id=?", (f"question:{q['id']}",)))
        make_sample.commit(repo, 3, 0, "LOAN-130", ["src/Loans/Reconcile.ts"],
                           "Fail only the broken item in a return batch", minutes=3)
        make_sample.commit(repo, 1, 0, "LOAN-131", ["src/Loans/Webhooks.ts", "config/appsettings.json"],
                           "Separate webhook secrets per environment", minutes=2,
                           content=f'"WebhookSecret": "{FAKE_KEY}", "Retries": 3')
        self.store.close()
        self.assertEqual(cli.main(["sense"]), 0)
        self.assertEqual(cli.main(["sleep"]), 0)
        self.store = st.Store()
        closed = self.store.one("select * from engrams where id=?", (q["id"],))
        self.assertEqual((closed["status"], closed["outcome"]), ("resolved", "answered"))
        self.assertIn("Only the broken item", closed["note"])
        self.assertIsNone(self.store.one("select id from nodes where id=?", (f"question:{q['id']}",)))
        scored = self.store.one("select * from engrams where id=?", (pred["id"],))
        self.assertEqual((scored["status"], scored["outcome"]), ("resolved", "right"))
        after = self.store.one("select confidence,seen from instincts where id=?", (basis,))
        self.assertAlmostEqual(after["confidence"], before["confidence"] + 0.05)
        self.assertEqual(after["seen"], before["seen"] + 1)
        self.assertEqual(sleep.scorecard(self.store)["right"], 1)
        pulse = json.loads(self.store.one("select data from pulses order by day desc limit 1")["data"])
        self.assertFalse(any("whole return batch" in d["question"] for d in pulse["decisions"]))
        self.assertTrue(self.store.one("select id from engrams where kind='decision' and text like '%only that item%'"))
        # the bogus closure of an item that was never open changed nothing
        self.assertEqual(self.n("select count(*) c from engrams where outcome='done'"), 0)

    def test_13_missed_prediction_costs_trust(self):
        inst = self.store.one("select id,confidence from instincts where status='active' order by id limit 1")
        pid = self.store.add_engram("prediction", "late", "Something that never showed up.", 0.6, "city-library",
                                    st.now(), [], [], due="2020-01-01", basis=f"i{inst['id']}")
        self.assertEqual(sleep.expire_predictions(self.store, "2026-01-01"), 1)
        row = self.store.one("select status,outcome from engrams where id=?", (pid,))
        self.assertEqual((row["status"], row["outcome"]), ("resolved", "wrong"))
        after = self.store.one("select confidence from instincts where id=?", (inst["id"],))
        self.assertAlmostEqual(after["confidence"], inst["confidence"] - 0.1)
        self.assertEqual(sleep.scorecard(self.store)["wrong"], 1)

    def test_14_diffs_and_redaction(self):
        sig = self.store.one("select * from signals where title like '%Separate webhook secrets%'")
        diff = json.loads(sig["refs"])["diff"]
        self.assertIn("@ src/Loans/Webhooks.ts", diff)
        self.assertIn("WebhookSecret", diff)
        self.assertIn("[redacted]", diff)
        self.assertNotIn(FAKE_KEY, sig["refs"] + sig["body"] + sig["title"])
        self.assertGreaterEqual(self.store.get("redactions", 0), 1)
        self.assertIn("diff:", sleep.render(sig))
        from myelint import redact
        clean, n = redact.scrub("postgres://app:pa55w0rdXYZ@db:5432/x and Authorization: Bearer abcdefghijklmnopqrstuvwx")
        self.assertEqual(n, 2)
        self.assertNotIn("pa55w0rdXYZ", clean)
        self.assertEqual(redact.scrub("the token bucket holds 500 requests")[1], 0)

    def test_15_standup(self):
        from myelint import standup
        text = standup.build(self.cfg, self.store)
        self.assertIn("Last worked (", text)
        self.assertIn("LIB-", text)                      # the owner (Sam) works on LIB tickets
        self.assertNotIn("LOAN-130", text)                # someone else's commit is not in my standup
        self.assertIn("Today", text)
        self.assertIn("Blockers", text)

    def test_17_investigates_the_code(self):
        """Open risks and questions are checked against the repo; only verified quotes count."""
        from myelint import investigate
        risk = self.store.one("select * from engrams where text like 'Late fees are rounded per item%'")
        self.assertEqual((risk["kind"], risk["outcome"]), ("risk", "fixed"))
        self.assertTrue(risk["note"].startswith("Checked in code"))
        fact = self.store.one("select * from engrams where title like 'Fixed:%'")
        sig = self.store.one("select * from signals where n=?", (json.loads(fact["evidence"])[0],))
        self.assertEqual(sig["kind"], "inspection")
        self.assertRegex(sig["body"], r"src/Loans/Fees\.ts:\d+  LOAN-119 Carry rounding remainder")
        self.assertNotIn("not in the file", sig["body"])              # the unverifiable quote was dropped
        self.assertTrue(self.store.one("select 1 x from signals where title like 'Code check (still true)%'"))
        # a finding built only on a fake quote and a path outside the repo changed nothing
        q = self.store.one("select * from engrams where text like 'What return batch size%'")
        self.assertIn(q["status"], ("active", "confirmed"))
        self.assertEqual(self.n("select count(*) c from signals where body like '%MaxBatchSize%' "
                                "or body like '%hostname%'"), 0)
        repo = Path(self.cfg["projects"][0]["repo"])
        self.assertIsNone(investigate.verify(repo, {"file": "../../etc/hostname", "quote": "localhost"}))
        self.assertIsNone(investigate.verify(repo, {"file": "src/Loans/Ledger.ts", "quote": "never written here"}))
        ok = investigate.verify(repo, {"file": "./src/Loans/Ledger.ts", "line": 99,
                                       "quote": "LOAN-103   Loan ledger"})
        self.assertEqual((ok["file"], ok["line"]), ("src/Loans/Ledger.ts", 1))
        self.assertEqual(investigate.candidates(self.store, "city-library", 9), [])  # not asked again for days

    def test_18_newer_knowledge_replaces_older(self):
        old = self.store.one("select * from engrams where text like 'Search results were first cached in memory%'")
        new = self.store.one("select * from engrams where text like 'The search cache moved to Redis%'")
        self.assertEqual(old["status"], "superseded")
        self.assertIn(f"Replaced by e{new['id']}", old["note"])
        self.assertEqual(new["status"], "active")                        # the reversed pair was refused
        self.assertIsNone(self.store.one("select id from nodes where id=?", (f"decision:{old['id']}",)))
        eng, _ = sleep.search(self.store, "search cache")
        order = [e["id"] for e in eng]
        self.assertLess(order.index(new["id"]), order.index(old["id"]))  # current first, replaced last
        eng, _ = sleep.search(self.store, "LOAN-119")                     # a ticket key pulls in what is known about it
        self.assertTrue(any("remainder goes to the last item" in e["text"] for e in eng))
        self.assertIn("rejected [", sleep.taste(self.store))             # verdicts feed the next sleep
        texts = [r["text"] for r in self.store.rows("select text from instincts where status='active'")]
        self.assertEqual(len(texts), len(set(texts)))                    # a rule learned twice is one rule, seen twice
        self.assertTrue(sleep.same_claim("Book Tom's review early.", "book tom's review early"))
        self.assertFalse(sleep.same_claim("Book Tom's review early.", "Loans break on Fridays."))

    def test_19_radar(self):
        from myelint import radar
        pulse = json.loads(self.store.one("select data from pulses order by day desc limit 1")["data"])
        self.assertTrue(any("Only Tom Becker has worked on src/Members" in o["text"] for o in pulse["radar"]))
        cited = [i for item in pulse["plan"] for i in item["evidence"] if isinstance(i, str)]
        self.assertTrue(cited and cited[0].startswith("o"))             # a plan item rests on a radar observation
        make_sample.commit(self.cfg["projects"][0]["repo"], 1, 0, "LIB-70", ["src/Catalog/Cache.ts"],
                           "Shorter cache expiry", minutes=1)
        self.store.close()
        cli.main(["sense"])
        self.store = st.Store()
        obs = radar.compute(self.cfg, self.store, Graph(self.store, self.cfg))
        hit = [o for o in obs if o["kind"] == "changed_under_you"]
        self.assertEqual(len(hit), 1)
        self.assertIn("Priya Nair changed src/Catalog/Cache.ts, which you last touched", hit[0]["text"])

    def test_20_note_closes_a_question(self):
        """Something said in a call is typed as a note; the next sleep turns it into knowledge."""
        q = self.store.one("select * from engrams where text like 'What return batch size%'")
        self.assertIn(q["status"], ("active", "confirmed"))
        self.store.close()
        self.assertEqual(cli.main(["note", "We agreed with the kiosk vendor to cap return batches at 250 (LOAN-127)"]), 0)
        self.assertEqual(cli.main(["note", "x"]), 1)
        self.assertEqual(cli.main(["sleep"]), 0)
        self.store = st.Store()
        note = self.store.one("select * from signals where kind='note'")
        self.assertEqual((note["mine"], note["project"]), (1, "city-library"))
        self.assertEqual(json.loads(note["refs"])["tickets"], ["LOAN-127"])
        self.assertTrue(self.store.one("select 1 x from edges where dst='ticket:LOAN-127' and rel='noted'"))
        closed = self.store.one("select status,outcome,note from engrams where id=?", (q["id"],))
        self.assertEqual((closed["status"], closed["outcome"]), ("resolved", "answered"))
        fact = self.store.one("select evidence from engrams where text like 'Return batches are capped at 250%'")
        self.assertEqual(json.loads(fact["evidence"]), [note["n"]])

    def test_21_one_run_at_a_time(self):
        with config.lock():
            with self.assertRaises(config.Busy):
                with config.lock():
                    pass
            self.assertEqual(cli.main(["tick"]), 0)      # the hourly job backs off quietly
            self.assertEqual(cli.main(["sleep"]), 1)     # a manual run is told to wait
        self.assertFalse((config.home() / "run.lock").exists())
        (config.home() / "run.lock").write_text("999999999 1")  # left behind by a crash long ago
        with config.lock():
            pass

    def test_22_outbox_and_bots(self):
        box = sorted((config.home() / "outbox").glob("*.txt"))
        self.assertTrue(box and len(box) <= 60)
        kinds = {f.name.rsplit("-", 1)[1][:-4] for f in box}
        self.assertTrue({"sleep", "pulse", "deep", "investigate"} <= kinds)
        sent = box[0].read_text()
        self.assertTrue(sent.startswith("TASK: "))
        self.assertNotIn(FAKE_KEY, "".join(f.read_text() for f in box))
        g = Graph(self.store, self.cfg)
        self.assertIsNone(g.person("dependabot[bot]", "", st.now(), "x"))
        self.assertIsNone(g.person("renovate", "", st.now(), "x"))
        self.assertEqual(g.person("Ana Talbot", "ana@example.com", st.now(), "x"), "person:ana-talbot")

    def test_23_time_travel(self):
        """The map can be rewound: an early day has less on it, and a question is there until it was settled."""
        g = Graph(self.store, self.cfg)
        days = g.timeline()
        self.assertGreater(len(days), 30)
        self.assertTrue(any(d["learned"] for d in days))
        live = g.snapshot("all")
        early = g.snapshot("all", at=days[10]["day"])
        self.assertTrue(live["live"])
        self.assertFalse(early["live"])
        self.assertEqual(early["day"], days[10]["day"])
        self.assertLess(len(early["nodes"]), len(live["nodes"]))
        strong = {n["id"]: n["strength"] for n in live["nodes"]}
        self.assertTrue(all(n["strength"] <= strong.get(n["id"], 99) + 30 for n in early["nodes"]))
        q = self.store.one("select * from engrams where kind='question' and status='resolved' and closed_at is not null")
        day_before = (date.fromisoformat(q["closed_at"][:10]) - timedelta(days=1)).isoformat()
        if day_before >= q["ts"][:10]:
            then = g.snapshot("all", at=day_before)
            self.assertIn(f"question:{q['id']}", {n["id"] for n in then["nodes"]})
        self.assertNotIn(f"question:{q['id']}", {n["id"] for n in live["nodes"]})

    def test_24_heat_and_check(self):
        """A risk score per code area, and what the brain knows about a change before it is committed."""
        rows = radar.heat(self.cfg, self.store, Graph(self.store, self.cfg))
        self.assertEqual(rows[0]["label"], "src/Catalog")                 # five fixes to the search cache
        self.assertTrue(all(0 <= r["score"] <= 100 and r["why"] for r in rows))
        self.assertEqual(rows, sorted(rows, key=lambda r: -r["score"]))
        proj = self.cfg["projects"][0]
        res = check.review(self.cfg, self.store, proj, ["src/Loans/Kiosk.ts", "brand/new/File.ts"])
        loans = next(a for a in res["areas"] if a["label"] == "src/Loans")
        self.assertTrue(loans["known"] and loans["decisions"])
        self.assertEqual(loans["heat"], next(r["score"] for r in rows if r["label"] == "src/Loans"))
        self.assertTrue(any(p["label"] == "tests/Loans" for p in loans["usually_with"]))
        self.assertFalse(next(a for a in res["areas"] if a["label"].startswith("brand")).get("known"))
        text = check.render(res, ui)
        self.assertIn("usually changes with this", text)
        self.assertNotIn("\033[", text)                                   # no colour codes when not a terminal
        repo = Path(proj["repo"])
        self.assertIn("advisory", check.hook(repo, True))
        hook = (repo / ".git" / "hooks" / "pre-commit").read_text()
        self.assertEqual(hook.count("myelint check --staged"), 1)
        check.hook(repo, True)                                            # adding twice does not duplicate it
        self.assertEqual((repo / ".git" / "hooks" / "pre-commit").read_text().count("myelint check"), 1)
        check.hook(repo, False)
        self.assertFalse((repo / ".git" / "hooks" / "pre-commit").exists())

    def test_25_decision_records(self):
        out = TMP / "adr"
        files = adr.export(self.store, "city-library", out)
        self.assertGreaterEqual(len(files), 4)
        self.assertTrue(all(re.match(r"\d{4}-[a-z0-9-]+\.md$", f) for f in files))
        index = (out / "README.md").read_text()
        self.assertIn("superseded", index)
        old = next(f for f in files if "superseded by" in (out / f).read_text().lower())
        body = (out / old).read_text()
        self.assertRegex(body, r"Superseded by \[\d{4}\]\(\d{4}-[a-z0-9-]+\.md\)")
        self.assertIn("## Context", body)
        self.assertRegex(body, r"commit [0-9a-f]{7,}")                    # every record cites where it came from

    def test_26_a_sense_anyone_can_add(self):
        """Drop one Python file into ~/.myelint/senses and it becomes a sense."""
        folder = config.home() / "senses"
        folder.mkdir(exist_ok=True)
        (folder / "wiki.py").write_text(
            'NAME = "wiki"\n'
            'def collect(cfg, store, since):\n'
            '    yield {"uid": "wiki:1", "source": "wiki", "kind": "note", "ts": since, "project": "city-library",\n'
            '           "actor": "Sam Carter", "title": "Runbook: failed returns", "body": "token=abcd1234abcd1234abcd",\n'
            '           "url": "", "refs": {}}\n')
        (folder / "broken.py").write_text("this is not python")
        log = []
        try:
            totals = senses.run(self.cfg, self.store, log.append)
        finally:
            shutil.rmtree(folder)
        self.assertEqual(totals.get("wiki"), 1)
        self.assertTrue(any("broken.py" in line for line in log))         # a bad plugin is reported, not fatal
        row = self.store.one("select * from signals where uid='wiki:1'")
        self.assertEqual(row["mine"], 1)
        self.assertNotIn("abcd1234abcd1234abcd", row["body"])             # plugin signals are scrubbed like any other

    def test_27_demo_and_doctor(self):
        """`myelint demo` works from nothing, offline, without touching the real brain."""
        home = TMP / "fresh-home"
        home.mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("MYELINT_")}
        env.update(HOME=str(home), USERPROFILE=str(home), PYTHONPATH=str(HERE.parent))
        run = lambda *a, **e: subprocess.run([sys.executable, "-m", "myelint", *a], capture_output=True,  # noqa: E731
                                             text=True, env={**env, **e}, timeout=120)
        r = run("demo", "--no-open")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("runs offline", r.stdout)
        demo = str(home / ".myelint-demo")
        status = json.loads(run("status", "--json", MYELINT_HOME=demo, MYELINT_ENGINE="offline").stdout)
        self.assertGreater(status["signals"], 30)
        self.assertEqual(status["engine"], "offline")
        self.assertGreater(status["engrams"], 5)
        areas = json.loads(run("areas", "--json", MYELINT_HOME=demo, MYELINT_ENGINE="offline").stdout)
        self.assertEqual(areas[0]["label"], "src/Catalog")
        self.assertFalse((home / ".myelint").exists())                   # the demo never creates the real brain
        doctor = run("doctor", "--json", MYELINT_HOME=demo)
        checks = json.loads(doctor.stdout)
        self.assertTrue(any(c["check"] == "the brain is set up" and c["ok"] for c in checks))
        self.assertTrue(all(c["fix"] for c in checks if not c["ok"]))     # every problem comes with a fix

    def test_28_view_api(self):
        httpd = server.serve(0, block=False)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def get(path):
            with opener.open(f"http://127.0.0.1:{httpd.server_address[1]}{path}", timeout=10) as r:
                return json.loads(r.read())
        try:
            live = get("/api/state?span=all")
            day = live["timeline"][12]["day"]
            past = get(f"/api/state?span=all&at={day}")
            self.assertTrue(live["live"] and not past["live"])
            self.assertEqual(past["day"], day)
            self.assertLess(len(past["graph"]["nodes"]), len(live["graph"]["nodes"]))
            self.assertIn("module:city-library/src/Loans", live["heat"])
            self.assertTrue(get("/api/state?span=all&at=not-a-date")["live"])   # a bad date is ignored
            self.assertEqual(get("/api/areas")[0]["label"], "src/Catalog")
            items = get("/api/decisions")
            self.assertTrue({"in force", "open", "settled", "replaced"} >= {i["state"] for i in items})
            gone = next(i for i in items if i["state"] in ("settled", "replaced"))
            detail = get(f"/api/node?id={gone['kind']}:{gone['id']}")          # off the live map, still on record
            self.assertEqual(detail["node"]["type"], gone["kind"])
            busy = next(t["day"] for t in live["timeline"] if t["n"])
            self.assertTrue(get(f"/api/day?d={busy}")["signals"])
        finally:
            httpd.shutdown()

    def _fresh(self, name, engine_cfg=None):
        """A second, empty brain in its own folder, so these tests cannot disturb the shared one."""
        home = TMP / name
        home.mkdir(exist_ok=True)
        if engine_cfg:
            (home / "config.json").write_text(json.dumps(engine_cfg))
        repo = TMP / (name + "-work") / "old-project"
        repo.mkdir(parents=True, exist_ok=True)
        make_sample.run(repo, "init", "-q", "-b", "main")
        make_sample.run(repo, "config", "user.name", make_sample.OWNER[0])
        make_sample.run(repo, "config", "user.email", make_sample.OWNER[1])
        make_sample.run(repo, "config", "commit.gpgsign", "false")
        return home, repo

    def test_29_reads_from_the_first_commit(self):
        """No window: the whole history is on the map. Recent work is read first, history after it."""
        fake = [sys.executable, str(HERE / "fake_claude.py")]
        home, repo = self._fresh("origin", {"engine": {"command": fake, "investigate": fake},
                                            "sleep": {"max_batches": 4, "max_chars": 200, "investigate": 0}})
        for i, days in enumerate((900, 700, 500, 400, 300)):
            make_sample.commit(repo, 0, days, f"OLD-{i}", ["core/a.ts"], f"Old work {i}", "x" * 150)
        for i, days in enumerate((20, 10, 1)):
            make_sample.commit(repo, 0, days, f"NEW-{i}", ["core/b.ts"], f"New work {i}", "y" * 150)
        saved = {k: os.environ.get(k) for k in ("MYELINT_HOME", "MYELINT_ENGINE")}
        os.environ["MYELINT_HOME"] = str(home)
        os.environ.pop("MYELINT_ENGINE", None)
        try:
            self.assertEqual(cli.main(["wake", str(repo), "--no-auto", "--no-claude", "--no-open"]), 0)
            self.assertEqual(config.load()["since_days"], 0)
            store = st.Store()
            self.assertEqual(store.one("select count(*) c from signals")["c"], 8)       # nothing was cut off
            days = Graph(store, config.load()).timeline()
            self.assertGreater(len(days), 890)                                          # the map goes back to day one
            unread = [r["title"] for r in store.rows("select title from signals where slept=0 order by ts")]
            self.assertEqual(unread, [f"OLD-{i} Old work {i}" for i in range(4)])       # 3 recent + the newest old one
            self.assertEqual(store.get("history_left"), 4)
            store.close()
            self.assertEqual(cli.main(["sleep"]), 0)                                    # the next night goes further back
            store = st.Store()
            self.assertEqual(store.get("history_left"), 0)
            self.assertEqual(store.one("select count(*) c from signals where slept=0")["c"], 0)
            store.close()
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_30_history_keeps_facts_not_old_questions(self):
        home, repo = self._fresh("oldq")
        make_sample.commit(repo, 0, 400, "OLD-1", ["core/a.ts"], "Pick a queue", "Decision: jobs go through one queue.")
        make_sample.commit(repo, 0, 390, "OLD-2", ["core/a.ts"], "Queue limits", "Question: how many workers do we need?")
        make_sample.commit(repo, 0, 2, "NEW-1", ["core/b.ts"], "Retry policy", "Question: how many retries are safe?")
        saved = {k: os.environ.get(k) for k in ("MYELINT_HOME", "MYELINT_ENGINE")}
        os.environ.update(MYELINT_HOME=str(home), MYELINT_ENGINE="offline")
        try:
            self.assertEqual(cli.main(["wake", str(repo), "--no-auto", "--no-claude", "--no-open"]), 0)
            store = st.Store()
            texts = {r["text"]: r["kind"] for r in store.rows("select text,kind from engrams")}
            self.assertEqual(texts.get("Jobs go through one queue."), "decision")       # old decisions are knowledge
            self.assertEqual(texts.get("How many retries are safe?"), "question")       # a recent question is tracked
            self.assertNotIn("How many workers do we need?", texts)                     # a year-old one is not reopened
            store.close()
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_31_setup_asks_nothing(self):
        repo = Path(self.cfg["projects"][0]["repo"])
        roots, guessed = discover.roots_for([], cwd=repo / "src" / "Loans")
        self.assertEqual((Path(roots[0]).resolve(), guessed), (repo.resolve(), False))   # anywhere inside a repo works
        self.assertEqual(discover.roots_for(["/some/where"]), (["/some/where"], False))
        self.assertRegex(discover.born(repo), r"^\d{4}-\d{2}-\d{2}$")
        _, other = self._fresh("someone-else")                                         # a clone you never committed to
        make_sample.commit(other, 2, 5, "X-1", ["a.ts"], "Not mine")
        repos, _ = discover.scan([str(repo), str(other)])
        me = {"emails": [make_sample.OWNER[1]]}
        self.assertEqual([r["name"] for r in discover.mine_only(repos, me)], ["city-library"])
        home = TMP / "noquestions"
        home.mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("MYELINT_")}
        env.update(HOME=str(home), USERPROFILE=str(home), PYTHONPATH=str(HERE.parent), MYELINT_ENGINE="offline",
                   MYELINT_HOME=str(home / "brain"))
        r = subprocess.run([sys.executable, "-m", "myelint", "wake", "--no-auto", "--no-claude", "--no-open"],
                           cwd=repo / "src", env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("from the first commit", r.stdout)
        self.assertNotIn("?", r.stdout.split("First sleep")[0].replace("<?>", ""))     # no questions on the way in
        self.assertIn("Optional, whenever you like", r.stdout)
        called = []
        real = cli.cmd_cortex
        cli.cmd_cortex = lambda args: called.append("cortex") or 0
        try:
            self.assertEqual(cli.main([]), 0)                                          # set up already: just open it
        finally:
            cli.cmd_cortex = real
        self.assertEqual(called, ["cortex"])
        self.assertFalse(config.busy())
        with config.lock():
            self.assertTrue(config.busy())

    def test_32_jira_without_a_token(self):
        """`connect jira --browser`: tickets are read through Claude Code in Chrome, looking only."""
        from myelint.senses import jira
        tools = " ".join(config.DEFAULT["engine"]["browse"])
        self.assertIn("--chrome", tools)
        for banned in ("computer", "form_input", "javascript", "file_upload", "find", "Bash", "Write", "Edit"):
            self.assertNotIn(banned, tools)                               # it can open and read, nothing else
        cfg = config.load()
        fake = [sys.executable, str(HERE / "fake_claude.py")]
        cfg["engine"]["browse"] = fake
        cfg["senses"]["jira"].update(enabled=True, via="chrome", base_url="https://jira.example", browse_max=5)
        self.store.set("jira_browsed", "")
        before = self.store.one("select count(*) c from signals where source='jira'")["c"]
        asked = jira.wanted(cfg, self.store, 5)
        self.assertTrue(asked and all(k.split("-")[0] in ("LIB", "LOAN") for k in asked))
        got = list(jira.collect(cfg, self.store, "2026-01-01T00:00:00Z"))
        self.assertEqual([g["refs"]["tickets"][0] for g in got], asked[:2])   # EVIL-1 was not asked for: dropped
        self.assertTrue(all(g["url"].startswith("https://jira.example/browse/") and g["refs"]["via"] == "chrome" for g in got))
        for g in got:
            self.store.add_signal(g)
        row = self.store.one("select body from signals where uid=?", (got[0]["uid"],))
        self.assertNotIn("hunter2hunter2", row["body"])                   # page text is redacted like anything else
        self.assertEqual(list(jira.collect(cfg, self.store, "2026-01-01T00:00:00Z")), [])   # once a day, not hourly
        self.assertEqual(self.store.one("select count(*) c from signals where source='jira'")["c"], before + 2)
        self.assertIn("TASK: browse", (sorted((config.home() / "outbox").glob("*"))[-1]).read_text())
        self.assertEqual(cli.main(["connect", "jira", "--browser", "--url", "https://jira.example/"]), 0)
        saved = config.load()["senses"]["jira"]
        self.assertEqual((saved["via"], saved["base_url"], saved["enabled"]), ("chrome", "https://jira.example", True))
        saved.update(enabled=False, via="api")
        c2 = config.load()
        c2["senses"]["jira"] = saved
        config.save(c2)

    def test_33_a_brain_the_team_shares(self):
        """Two developers, two machines, one repo: knowledge travels as a file, and only what can be checked."""
        from myelint import share
        cfg = config.load()
        proj = cfg["projects"][0]
        repo, path = Path(proj["repo"]), share.path_for(proj)
        self.store.add_signal({"uid": "note:private-1", "source": "note", "kind": "note", "ts": st.now(),
                               "project": proj["name"], "actor": cfg["me"]["name"], "mine": True,
                               "title": "Private remark", "body": "", "url": "", "refs": {}})
        note = self.store.one("select n from signals where uid='note:private-1'")["n"]
        private = "Only said out loud: we may drop the kiosk vendor next year."
        self.store.add_engram("decision", "Private", private, 0.8, proj["name"], st.now(), [], [note])
        self.store.db.commit()
        proj["share"] = True

        # --- developer A writes what the team can check
        self.assertGreater(share.export(cfg, self.store, proj), 5)
        recs = share.read(path)
        self.assertNotIn(private, {r["text"] for r in recs.values()})                 # a note never leaves the machine
        self.assertTrue({r["kind"] for r in recs.values()} <= set(share.KINDS))       # no promises, no predictions
        for r in recs.values():
            self.assertTrue(r["evidence"] and all(re.fullmatch(r"c:[0-9a-f]{7,}|pr:\d+|t:[A-Z0-9]+-\d+", x) for x in r["evidence"]))
            self.assertFalse(any(proj["name"] in n or re.search(r"(decision|risk|question):\d", n) for n in r["nodes"]))
        self.assertEqual((path.parent / ".gitattributes").read_text(), "shared.jsonl merge=union\n")
        before = path.read_text()
        self.assertEqual(share.export(cfg, self.store, proj), 0)
        self.assertEqual(path.read_text(), before)                                   # nothing new: no noise in git

        # --- developer B: another machine, another folder name, no Claude Code
        clone = TMP / "mate" / "lib-clone"
        clone.parent.mkdir(exist_ok=True)
        make_sample.run(TMP, "clone", "-q", str(repo), str(clone))
        make_sample.run(clone, "config", "user.name", "Tom Becker")
        make_sample.run(clone, "config", "user.email", "tom@example.com")
        shutil.copytree(path.parent, clone / ".myelint")                             # stands in for commit + pull
        theirs = clone / ".myelint" / "shared.jsonl"
        some = next(r for r in recs.values() if r["kind"] == "risk")
        with theirs.open("a") as f:                                                   # what a union merge can leave behind
            f.write(json.dumps({"kind": "fact", "text": "Made up: the moon server handles returns.", "evidence": ["c:deadbeef00"]}) + "\n")
            f.write(json.dumps({**some, "confirmed_by": ["Aiko Mori"], "updated": "2000-01-01T00:00:00Z"}) + "\n")
        saved = {k: os.environ.get(k) for k in ("MYELINT_HOME", "MYELINT_ENGINE")}
        os.environ.update(MYELINT_HOME=str(TMP / "mate-home"), MYELINT_ENGINE="offline")
        try:
            self.assertEqual(cli.main(["wake", str(clone), "--no-auto", "--no-claude", "--no-open"]), 0)
            cfg_b = config.load()
            proj_b = cfg_b["projects"][0]
            self.assertTrue(proj_b["share"])                                          # the repo carries one: joined, unasked
            self.assertEqual(cfg_b["me"]["name"], "Tom Becker")
            b = st.Store()
            got = b.rows("select * from engrams where origin!=''")
            self.assertGreater(len(got), 3)
            self.assertEqual({g["origin"] for g in got}, {"Sam Carter"})
            for g in got:                                                             # every one rests on a commit B has too
                self.assertTrue(all(b.one("select n from signals where n=?", (n,)) for n in json.loads(g["evidence"])))
            self.assertTrue(any("module:lib-clone/src/Loans" in g["nodes"] for g in got))
            self.assertFalse(b.one("select id from engrams where text like 'Made up:%'"))   # no evidence here: not taken in
            folded = share.read(theirs)
            self.assertIn("Made up: the moon server handles returns.", {r["text"] for r in folded.values()})   # but kept for others
            self.assertEqual(folded[some["id"]]["confirmed_by"], ["Aiko Mori"])       # doubled line folded into one
            asked = next(r for r in folded.values() if r["kind"] == "risk" and r["status"] == "active")
            mine = next(e for e in b.rows("select * from engrams where kind='risk'")
                        if share.key("risk", e["text"]) == asked["id"] or share._same(e["text"], asked["text"], 0.35))
            b.db.execute("update engrams set status='resolved', note='Separate secrets since Monday.' where id=?", (mine["id"],))
            wrong = next(g for g in got if g["id"] != mine["id"])
            b.db.execute("update engrams set status='rejected' where id=?", (wrong["id"],))
            b.db.commit()
            share.export(cfg_b, b, proj_b)
            after = share.read(theirs)
            self.assertEqual(after[share.key(wrong["kind"], wrong["text"])]["rejected_by"], ["Tom Becker"])
            b.close()
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

        # --- back on A's machine after a pull
        shutil.copy(theirs, path)
        self.assertEqual(after[asked["id"]]["status"], "resolved")
        open_before = self.store.one("select count(*) c from engrams where kind='risk' and status in ('active','confirmed')")["c"]
        res = share.take_in(cfg, self.store, Graph(self.store, cfg), proj)
        self.assertEqual(res["new"], 0)                # B's offline brain found the same things in other words: no doubles
        self.assertEqual(res["waiting"], 1)                                           # the made-up line still has no evidence
        self.assertEqual(res["settled"], 1)                                           # what B settled is settled for A too
        self.assertEqual(self.store.one("select count(*) c from engrams where kind='risk' "
                                        "and status in ('active','confirmed')")["c"], open_before - 1)
        self.assertEqual(self.store.one("select note from engrams where kind='risk' and status='resolved' "
                                        "and note like 'Separate secrets%'")["note"], "Separate secrets since Monday.")
        share.export(cfg, self.store, proj)
        self.assertEqual(share.read(path)[share.key(wrong["kind"], wrong["text"])]["rejected_by"], ["Tom Becker"])
        self.assertTrue(self.store.one("select id from engrams where text=? and status!='rejected'", (wrong["text"],)))  # A keeps its own view
        self.assertEqual(cli.main(["share", "status"]), 0)
        shutil.rmtree(path.parent)

    def test_34_forecast_algorithms(self):
        """Each algorithm against numbers worked out by hand."""
        from myelint import forecast as fc
        self.assertAlmostEqual(fc.chance(0.05, 14), 1 - math.exp(-0.7), places=9)          # Poisson
        self.assertAlmostEqual(fc.rate([], 0, 100, base=0.01), fc.rate([], 0, 100, base=0.01))
        quiet, busy = fc.rate([], 0, 100, 0.01), fc.rate([95, 98], 0, 100, 0.01)
        old = fc.rate([5, 8], 0, 100, 0.01)
        self.assertTrue(quiet < old < busy)                                                 # recent fixes count more
        self.assertAlmostEqual(fc.rate([], 99, 100, 0.02), 0.02, places=2)                  # no history: the project rate
        total, trend = fc.holt([1, 2, 3, 4, 5, 6])
        self.assertAlmostEqual(total, 7 + 8, delta=0.6)                                     # a straight line continues
        self.assertGreater(trend, 0.8)
        self.assertEqual(fc.holt([3, 3, 3, 3])[0], 6.0)
        self.assertTrue(fc.surge([1, 2, 1, 2, 1, 2, 9]))                                    # EWMA control chart
        self.assertFalse(fc.surge([4, 5, 4, 5, 4, 5, 6]))
        self.assertFalse(fc.surge([0, 0, 0, 0, 0, 0, 2]))                                   # two commits are not a surge
        curve = fc.kaplan_meier([(2, True), (4, True), (4, False), (6, True), (9, False)])  # Kaplan-Meier, censored
        self.assertEqual([d for d, _ in curve], [2, 4, 6])
        self.assertAlmostEqual(curve[0][1], 0.8)
        self.assertAlmostEqual(curve[1][1], 0.6)
        self.assertAlmostEqual(curve[2][1], 0.3)
        self.assertEqual((fc.quantile(curve, 0.5), fc.quantile(curve, 0.9)), (6, None))
        self.assertAlmostEqual(fc.brier([(0.8, 1), (0.3, 0)]), (0.04 + 0.09) / 2)
        commit = lambda t, who, files, fix=False: {"t": t, "project": "p", "areas": ["src/A"], "files": files,  # noqa: E731
                                                   "who": who, "fix": fix}
        cs = [commit(1, "ann", ["a.py", "b.py"]), commit(2, "ann", ["a.py"]), commit(3, "ann", ["a.py", "b.py"]),
              commit(4, "bob", ["c.py"]), commit(5, "bob", ["c.py", "a.py"]), commit(6, "ann", ["a.py", "b.py", "d.py"])]
        authors = fc.authorship(cs)
        self.assertEqual(authors[("p", "a.py")], ["ann"])                                   # degree of authorship
        self.assertEqual(authors[("p", "c.py")], ["bob"])
        self.assertEqual(fc.truck_factor(authors), ["ann"])                                 # 3 of 4 files are ann's alone
        rules = fc.rules(cs, "p", ["a.py"])
        self.assertEqual((rules[0]["file"], rules[0]["times"], rules[0]["of"], rules[0]["confidence"]), ("b.py", 3, 5, 0.6))
        self.assertEqual(fc.rules(cs, "p", ["a.py", "b.py"]), [])                           # both already in the change
        self.assertEqual(fc.weekly([99, 98, 92, 80], 100, weeks=3), [1, 1, 2])
        rank = sleep.pagerank(self.store, ["module:city-library/src/Loans"])                # personalised PageRank
        self.assertAlmostEqual(sum(rank.values()), 1.0, places=6)
        self.assertEqual(max(rank, key=rank.get), "module:city-library/src/Loans")
        self.assertGreater(rank.get("module:city-library/tests/Loans", 0), rank.get("module:city-library/src/Members", 0))

    def test_35_forecast_that_grades_itself(self):
        from myelint import forecast as fc
        cfg, graph = config.load(), Graph(self.store, self.cfg)
        out = fc.build(cfg, self.store, graph, keep=True)
        top = out["areas"][0]
        self.assertEqual(top["label"], "src/Catalog")                                       # the area with the most fixes
        self.assertTrue(all(0 <= a["chance"] <= 1 and len(a["weeks"]) == 12 and a["why"] for a in out["areas"]))
        self.assertGreater(top["chance"], out["areas"][-1]["chance"])
        self.assertGreaterEqual(out["knowledge"]["truck_factor"], 1)
        self.assertTrue(any(s["person"] == "Tom Becker" and "src/Members" in s["areas"] for s in out["knowledge"]["sole_author"]))
        live = self.store.rows("select * from forecasts")
        self.assertEqual(len(live), len(out["areas"]))
        fc.build(cfg, self.store, graph, keep=True)
        self.assertEqual(len(self.store.rows("select * from forecasts")), len(live))         # once a week, not every run
        # move the stored forecasts into the past: they come due and are scored against what happened
        self.store.db.execute("update forecasts set made=?, due=?", (st.to_utc(st.epoch(st.now()) - 40 * 86400),
                                                                     st.to_utc(st.epoch(st.now()) - 20 * 86400)))
        self.store.db.commit()
        record = fc.build(cfg, self.store, graph)["record"]["live"]
        self.assertEqual(record["n"], len(live))
        self.assertTrue(0 <= record["brier"] <= 1)
        hit = self.store.one("select outcome from forecasts where subject='module:city-library/src/Loans'")["outcome"]
        self.assertEqual(hit, 1.0)                                                          # a fix did land there in that window
        self.assertEqual(self.store.one("select outcome from forecasts where subject='module:city-library/src/Api'")["outcome"], 0.0)
        # replaying the method on a long history gives a score against the base rate
        cs = [{"t": float(d), "project": "p", "areas": ["hot" if d % 3 else "calm"], "files": [], "who": "x",
               "fix": d % 3 == 1 and d % 2 == 0} for d in range(0, 400, 2)]
        bt = fc.backtest(cs, 400.0)
        self.assertGreater(bt["n"], 60)
        self.assertGreater(bt["skill"], 0)                          # 'hot' gets fixes and 'calm' never does: better than the base rate
        text = fc.render(out, ui)
        self.assertIn("Where a fix is most likely", text)
        self.assertIn("too little history", text)                                           # says so instead of bluffing
        res = check.review(cfg, self.store, cfg["projects"][0], ["src/Loans/Fees.ts"])
        area = next(a for a in res["areas"] if a["label"] == "src/Loans")
        self.assertAlmostEqual(area["fix_chance"], next(a["chance"] for a in out["areas"] if a["label"] == "src/Loans"), places=2)
        self.assertTrue(all(r["confidence"] >= 0.5 and r["times"] >= 2 for r in area["rules"]))
        self.assertIn("chance of a fix here", check.render(res, ui))
        httpd = server.serve(0, block=False)
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:{httpd.server_address[1]}/api/forecast", timeout=10) as r:
                api = json.loads(r.read())
            self.assertEqual(api["areas"][0]["label"], "src/Catalog")
        finally:
            httpd.shutdown()

    def test_36_forecast_for_the_work_not_only_the_code(self):
        """Delivery dates, business rules that keep moving, promises: the same history, read as work."""
        from myelint import forecast as fc
        self.assertEqual(fc.monte_carlo(0, [1, 2]), {"p50": 0, "p85": 0})
        self.assertIsNone(fc.monte_carlo(5, [0, 0, 0]))                                    # nothing ever finished: no date
        self.assertEqual(fc.monte_carlo(6, [2, 2, 2]), {"p50": 3, "p85": 3})                # a steady pace is exact
        sim = fc.monte_carlo(10, [0, 1, 2, 3, 4])
        self.assertEqual(sim, fc.monte_carlo(10, [0, 1, 2, 3, 4]))                          # same question, same answer
        self.assertTrue(3 <= sim["p50"] <= sim["p85"] <= 12)
        self.assertGreater(fc.monte_carlo(20, [0, 1, 2, 3, 4])["p50"], sim["p50"])          # more work takes longer
        c = lambda t, key: {"t": float(t), "project": "p", "areas": ["a"], "files": [], "who": "x", "fix": False,  # noqa: E731
                            "tickets": [key]}
        cs = [c(1, "T-1"), c(3, "T-1"), c(10, "T-2"), c(11, "T-2"), c(20, "T-3"), c(58, "T-4"), c(59, "T-4")]
        ts = fc.tickets(self.store, cs, 60.0, project="p")
        self.assertEqual({k[1]: (t["done"], t["days"]) for k, t in ts.items()},
                         {"T-1": (True, 3.0), "T-2": (True, 2.0), "T-3": (True, 1.0), "T-4": (False, 3.0)})

        cfg, graph = config.load(), Graph(self.store, self.cfg)
        out = fc.build(cfg, self.store, graph)
        d = out["delivery"]
        self.assertGreater(d["in_progress"], 0)
        alone = fc.delivery(self.store, cs, 60.0, st.now(), project="p")
        self.assertEqual((alone["tracked"], alone["in_progress"], alone["finished"]), (False, 1, 3))   # git only: a guess, and it says so
        self.assertTrue(d["half_by"] <= d["likely_by"])
        self.assertRegex(d["likely_by"], r"^\d{4}-\d{2}-\d{2}$")
        topics = {t["label"]: t for t in out["topics"]}
        self.assertIn("Search cache", topics)                                               # a business topic, not a folder
        self.assertTrue(all(0 <= t["moves"] <= 1 for t in topics.values()))
        cache, fees = topics["Search cache"], topics["Late fee split"]
        self.assertGreater(cache["moves"], fees["moves"])                                   # decided twice and replaced once
        self.assertIn("1 replaced", cache["why"])
        self.assertEqual(fees["areas"], ["src/Loans"])
        loans = next(a for a in out["areas"] if a["label"] == "src/Loans")
        self.assertAlmostEqual(fees["fix"], loans["chance"], places=2)                      # one area behind it: the same chance
        self.store.add_engram("promise", "p1", "Sam will write the runbook for failed returns.", 0.7, "city-library",
                              st.to_utc(st.epoch(st.now()) - 9 * 86400), [], [1], due="2020-01-01")
        self.store.add_engram("promise", "p2", "Tom will review the kiosk client next week.", 0.7, "city-library",
                              st.now(), [], [1], due="2099-01-01")
        self.store.db.commit()
        pr = fc.build(cfg, self.store, graph)["promises"]
        late = next(p for p in pr["open"] if p["due"] == "2020-01-01")
        coming = next(p for p in pr["open"] if p["due"] == "2099-01-01")
        self.assertTrue(late["overdue"] and late["chance"] is None)
        self.assertAlmostEqual(coming["chance"], (pr["kept"] + 1) / (pr["kept"] + pr["broken"] + 2), places=2)   # Laplace
        self.assertGreaterEqual(pr["broken"], 1)
        lines = fc.headline(fc.build(cfg, self.store, graph))
        self.assertTrue(any("tickets in progress" in x for x in lines))                     # the work comes first
        text = fc.render(fc.build(cfg, self.store, graph), ui)
        for part in ("When the work in progress will be done", "Rules and topics likely to move", "Promises", "past its date"):
            self.assertIn(part, text)
        self.store.db.execute("delete from engrams where title in ('p1','p2')")
        self.store.db.commit()

    def test_37_for_the_team(self):
        """Who knows this, the week on one page, and a first-day brief: no model, nothing private."""
        from myelint import team
        cfg, graph = config.load(), Graph(self.store, self.cfg)
        proj = cfg["projects"][0]
        res = team.who(cfg, self.store, graph, "src/Loans", proj)
        self.assertEqual(res["people"][0]["name"], "Priya Nair")                           # she wrote most of it
        self.assertIn("main author of", res["people"][0]["why"][0])
        self.assertFalse(res["alone"])
        self.assertAlmostEqual(sum(p["share"] for p in res["people"]), 1.0, delta=0.03)
        text = team.render_who(res, ui)
        self.assertIn("Ask Priya Nair first. If they are away:", text)
        solo = team.who(cfg, self.store, graph, "src/Members", proj)
        self.assertTrue(solo["alone"])                                                      # one person: says so
        self.assertIn("Nobody else knows this well", team.render_who(solo, ui))
        self.assertEqual(team.who(cfg, self.store, graph, "LOAN-119", proj)["people"][0]["name"], "Priya Nair")
        self.assertIsNone(team.who(cfg, self.store, graph, "something nobody ever mentioned", proj))
        self.store.add_signal({"uid": "note:private-2", "source": "note", "kind": "note", "ts": st.now(),
                               "project": proj["name"], "actor": cfg["me"]["name"], "mine": True,
                               "title": "Private", "body": "", "url": "", "refs": {}})
        note = self.store.one("select n from signals where uid='note:private-2'")["n"]
        secret = "Said in the corridor only: the vendor contract may not be renewed."
        self.store.add_engram("decision", "Secret", secret, 0.8, proj["name"], st.now(), [], [note])
        self.store.db.commit()
        week = team.digest(cfg, self.store, graph, proj, days=60)
        for part in ("# city-library: the week to", "## Decided", "## Coming up", "_commit ", "Nothing from anyone's private notes"):
            self.assertIn(part, week)
        self.assertNotIn(secret, week)                                                      # a note never reaches the team page
        self.assertRegex(week, r"_commit [0-9a-f]{7} by [A-Z][a-z]+ [A-Z][a-z]+, \d{4}-\d{2}-\d{2}")   # every line says where from
        quiet = team.digest(cfg, self.store, graph, {"name": "nothing-here", "repo": "/nowhere"}, days=7)
        self.assertIn("Nothing was decided", quiet)
        first_day = team.onboarding(cfg, self.store, graph, proj)
        for part in ("# Starting on city-library", "## Why things are the way they are", "## Who to ask", "**src/Loans**: Priya Nair"):
            self.assertIn(part, first_day)
        self.assertNotIn(secret, first_day)
        self.assertNotIn("only you work here", first_day)                                   # written for someone else to read
        self.store.db.execute("delete from engrams where title='Secret'")
        self.store.db.commit()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["who", "src/Loans", "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["people"][0]["name"], "Priya Nair")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["ask", "why did the cache move", "--json"]), 0)     # `ask` is the everyday word
        self.assertIn("answer", json.loads(out.getvalue()))
        target = TMP / "digest.md"
        self.assertEqual(cli.main(["digest", "--out", str(target)]), 0)
        self.assertIn("the week to", target.read_text())

    def test_38_it_shows_you_around(self):
        """After setup: three things to try. In the view: a tour, once. For a team: a walkthrough."""
        from myelint import share
        httpd = server.serve(0, block=False)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        try:
            self.store.set("toured", "")
            with opener.open(base + "/api/state", timeout=10) as r:
                self.assertTrue(json.loads(r.read())["tour"])                               # first visit: show the tour
            req = urllib.request.Request(base + "/api/toured", data=b"{}", headers={"X-Myelint": "1", "Content-Type": "application/json"})
            with opener.open(req, timeout=10) as r:
                self.assertTrue(json.loads(r.read())["ok"])
            with opener.open(base + "/api/state", timeout=10) as r:
                self.assertFalse(json.loads(r.read())["tour"])                              # and never again
        finally:
            httpd.shutdown()
        page = (HERE.parent / "myelint" / "web" / "index.html").read_text()
        self.assertIn("This is your project", page)
        cfg = config.load()
        proj = cfg["projects"][0]
        repo = Path(proj["repo"])
        head = make_sample.run(repo, "rev-parse", "HEAD") if False else subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["team"]), 0)
        text = out.getvalue()
        for part in ("One shared memory for city-library", "git add .myelint/", "A message you can paste", "myelint digest",
                     "Nothing is committed for you"):
            self.assertIn(part, text)
        self.assertTrue(config.load()["projects"][0]["share"])
        self.assertTrue(share.path_for(proj).is_file())
        self.assertEqual(subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout, head)  # no commit made
        shutil.rmtree(share.path_for(proj).parent)
        c2 = config.load()
        c2["projects"][0]["share"] = False
        config.save(c2)
        home = TMP / "firststeps"
        home.mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("MYELINT_")}
        env.update(HOME=str(home), USERPROFILE=str(home), PYTHONPATH=str(HERE.parent), MYELINT_ENGINE="offline",
                   MYELINT_HOME=str(home / "brain"))
        r = subprocess.run([sys.executable, "-m", "myelint", "wake", "--no-auto", "--no-claude", "--no-open"],
                           cwd=repo, env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        for part in ("Three things to try now", "myelint ask", "myelint check", "myelint digest", "myelint team"):
            self.assertIn(part, r.stdout)

    def test_39_did_it_work(self):
        """Every decision with what happened in the code after it; a verdict only when chance is an unlikely explanation."""
        from myelint import mcp, outcomes as oc, team
        self.assertAlmostEqual(oc.binom_two_sided(5, 0), 0.0625)
        self.assertAlmostEqual(oc.binom_two_sided(10, 5), 1.0)
        self.assertEqual(oc.judge(5, 0, 2, 2)[0], "fewer")
        self.assertEqual(oc.judge(0, 5, 2, 2)[0], "more")
        self.assertEqual(oc.judge(4, 1, 2, 2)[0], "leaning_fewer")                          # fewer, but it could be chance
        self.assertEqual(oc.judge(5, 0, 10, 0)[0], "leaning_fewer")                         # the code simply went quiet
        self.assertEqual(oc.judge(3, 2, 2, 2)[0], "same")
        self.assertEqual(oc.judge(1, 1, 5, 5), ("quiet", None))                             # too few fixes to compare

        c = lambda n, t, fix=False, f="a.ts": {"n": n, "t": float(t), "project": "p", "files": {f}, "areas": {"core"}, "fix": fix}  # noqa: E731
        cs = [c(1, 5)] + [c(10 + i, d, True) for i, d in enumerate((10, 20, 30, 40, 50))] + [c(2, 15), c(3, 60), c(4, 65), c(5, 75)]
        cs.sort(key=lambda x: x["t"])
        scope = {"files": {"a.ts"}, "areas": set()}
        m = oc.measure(cs, "p", scope, 60.0, 120.0, skip={3})
        self.assertEqual((m["verdict"], m["window"], m["before"]["fixes"], m["after"]["fixes"]), ("fewer", 55, 5, 0))
        self.assertEqual(oc.measure(cs, "p", scope, 60.0, 70.0)["verdict"], "early")        # ten days is not enough
        born = oc.measure(cs, "p", scope, 7.0, 120.0)
        self.assertEqual((born["verdict"], born["after"]["fixes"]), ("new", 5))             # no before: only what followed
        self.assertEqual(oc.measure(cs, "other", scope, 60.0, 120.0)["verdict"], "new")     # another project's files do not count
        by_area = oc.measure(cs, "p", {"files": set(), "areas": {"core"}}, 60.0, 120.0, skip={3})
        self.assertEqual(by_area["verdict"], "fewer")                                       # falls back to the code area

        import random
        rnd = random.Random(3)
        flat = [c(i, i * 1.5, rnd.random() < 0.3, f"f{i % 4}.ts") for i in range(400)]      # nothing ever changes here
        pl = oc.placebo(flat, 600.0)
        self.assertGreater(pl["judged"], 100)
        self.assertLessEqual(pl["rate"], 0.15)                                              # so few commits look like a turning point

        home = TMP / "scorecard"
        home.mkdir(exist_ok=True)
        make_sample.main(str(TMP / "scorecard-work"))
        saved = {k: os.environ.get(k) for k in ("MYELINT_HOME", "MYELINT_ENGINE")}
        os.environ.update(MYELINT_HOME=str(home), MYELINT_ENGINE="offline")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["wake", str(TMP / "scorecard-work"), "--no-auto", "--no-claude", "--no-open"]), 0)
            cfg, store = config.load(), st.Store()
            graph = Graph(store, cfg)
            res = oc.build(cfg, store, graph)
            got = {o["title"][:22]: o for o in res["decisions"]}
            redis, memory = got["Move the search cache "], got["Cache search results i"]
            self.assertEqual((redis["verdict"], redis["before"]["fixes"], redis["after"]["fixes"]), ("fewer", 5, 0))
            self.assertIn("unlikely to be chance", redis["line"])
            self.assertNotIn("because", " ".join(o["line"] for o in res["decisions"]))      # what followed, never why
            self.assertEqual((memory["verdict"], memory["after"]["fixes"]), ("new", 5))
            self.assertTrue(any(o["verdict"] == "early" and o["ready_day"] for o in res["decisions"]))
            s = res["summary"]
            self.assertEqual((s["judged"], s["fewer"], s["more"]), (1, 1, 0))
            self.assertIsNone(res["placebo"]["rate"])                                       # two months: too little to test itself
            self.assertIn("read the verdicts as hints", oc.trust(res))
            text = oc.render(res, ui)
            self.assertIn("not that the decision caused it", text)
            self.assertNotIn("\033[", text)
            page = team.digest(cfg, store, graph, cfg["projects"][0])
            self.assertIn("## What followed earlier decisions", page)                       # it became old enough this week
            self.assertIn("5 fixes in the 22 days before, 0 in the 22 days after", page)
            files = adr.export(store, cfg["projects"][0]["name"], TMP / "scorecard-adr", graph)
            record = (TMP / "scorecard-adr" / next(f for f in files if "redis" in f)).read_text()
            self.assertIn("## What followed", record)
            self.assertIn("src/Catalog", mcp.tool_context(cfg, store, {"about": "src/Catalog"}))
            self.assertIn("what followed: 5 fixes", mcp.tool_context(cfg, store, {"about": "src/Catalog"}))
            rows = server.decisions(cfg, store)
            self.assertTrue(all("after" in r for r in rows if r["kind"] == "decision"))
            self.assertEqual(next(r for r in rows if r["id"] == redis["id"])["after"]["mark"], "better")
            store.close()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["decisions", "--json"]), 0)
            self.assertEqual(json.loads(out.getvalue())["summary"]["fewer"], 1)
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_10_mcp_server(self):
        """Drive `myelint mcp` the way Claude Code does: JSON-RPC lines over stdio."""
        repo = self.cfg["projects"][0]["repo"]
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "brain_context", "arguments": {"about": repo + "/src/Loans/Kiosk.ts"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "brain_recall", "arguments": {"question": "idempotency key"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "brain_today", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
             "params": {"name": "brain_context", "arguments": {"about": "LOAN-119"}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
             "params": {"name": "brain_context", "arguments": {"about": "something nobody mentioned"}}},
            {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 9, "method": "ping"},
        ]
        out = subprocess.run([sys.executable, "-m", "myelint", "mcp"], capture_output=True, text=True, cwd=repo,
                             input="not json\n" + "\n".join(json.dumps(m) for m in msgs) + "\n", timeout=60,
                             env={**os.environ, "PYTHONPATH": str(HERE.parent)})
        self.assertEqual(out.stderr, "")
        res = {r["id"]: r for r in map(json.loads, out.stdout.splitlines())}
        self.assertEqual(res[None]["error"]["code"], -32700)          # garbage in, protocol error out
        self.assertEqual(sorted(k for k in res if k), [1, 2, 3, 4, 5, 6, 7, 8, 9])  # the notification got no reply
        self.assertEqual(res[1]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual([t["name"] for t in res[2]["result"]["tools"]],
                         ["brain_context", "brain_recall", "brain_today", "brain_standup"])
        text = lambda i: res[i]["result"]["content"][0]["text"]  # noqa: E731
        self.assertIn("# src/Loans (module in city-library)", text(3))   # a file resolves to its code area
        self.assertIn("idempotency key", text(3))
        self.assertIn("evidence:", text(3))
        self.assertIn("Learned rules", text(3))
        self.assertIn("e6 [decision]", text(4))
        self.assertIn("Pulse for", text(5))
        self.assertIn("Project profile", text(5))                           # scoped to the repo it was started in
        self.assertIn("remainder goes to the last item", text(6))
        self.assertIn("no node for", text(7))
        self.assertEqual(res[8]["error"]["code"], -32602)
        self.assertEqual(res[9]["result"], {})

    def test_11_wake_is_one_command(self):
        import io
        from contextlib import redirect_stdout
        from unittest import mock
        from myelint import auto
        buf = io.StringIO()
        with mock.patch.object(auto, "on", return_value="scheduler ok") as on, \
                mock.patch.object(auto, "claude_on", return_value="claude ok") as con, \
                mock.patch.object(auto, "spawn_cortex") as view, redirect_stdout(buf):
            self.assertEqual(cli.main(["wake", str(TMP / "work"), "--yes"]), 0)
        self.assertTrue(on.called and con.called and view.called)
        self.assertIn("That is all.", buf.getvalue())
        with mock.patch.object(auto, "on") as on, mock.patch.object(auto, "claude_on") as con, \
                mock.patch.object(auto, "spawn_cortex") as view, redirect_stdout(io.StringIO()):
            cli.main(["wake", str(TMP / "work"), "--yes", "--no-auto", "--no-claude", "--no-open"])
        self.assertFalse(on.called or con.called or view.called)

    def test_09_offline_mode(self):
        os.environ["MYELINT_ENGINE"] = "offline"
        try:
            self.assertFalse(engine.available(self.cfg))
            got = sleep.offline_consolidate(self.store.rows("select * from signals where source='git'"))
            kinds = {e["kind"] for e in got["engrams"]}
            self.assertEqual(kinds, {"decision", "risk", "question", "fact"})
            more = sleep.offline_consolidate([{"n": 1, "title": "x", "actor": "A", "refs": "{}",
                                               "body": "Promise: Priya sends the limits to Tom by Friday."}])
            self.assertEqual(more["engrams"][0]["kind"], "promise")
        finally:
            os.environ.pop("MYELINT_ENGINE")


if __name__ == "__main__":
    unittest.main(verbosity=2)