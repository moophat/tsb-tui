"""Chain collections validate linked evidence; legacy checks grade ordinary sessions only."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from tsbc import _binfmt as bf
from tsbc import artifacts, profiles, verify
from tsbc._run import Run
from tsbc.fixtures import load_fixtures
from tsbc.schema import Registry

from . import CONTRACT
from .test_artifacts import SID, build, frames, jsonl, recording_bytes, tap_bytes
from .test_artifacts_v02 import RS, build_e1, e1_files


class ChainCollection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        cases = json.loads((CONTRACT / "fixtures/C8/terminal-continuation-chain.json").read_text())
        doc = cases["case"]["instances"][0]["doc"]
        state_fixture = json.loads((CONTRACT / "fixtures/C6/continuity-record-valid.json").read_text())
        state = copy.deepcopy(state_fixture["case"]["instances"][0]["doc"])
        state["session"]["id"] = doc["session_id"]
        state["recording_path"] = doc["pairs"][0]["path"]
        state["recording_next_generation"] = len(doc["pairs"])
        files, pairs = {}, []
        for pair in doc["pairs"]:
            tty = pair["path"]
            side = tty.removesuffix(".ttyrec") + ".dir"
            files[tty] = bytes.fromhex(pair["ttyrec_hex"])
            files[side] = bytes.fromhex(pair["sidecar_hex"])
            pairs.append({"ttyrec": tty, "sidecar": side})
        build(self.root, files)
        self.manifest = json.loads((self.root / "collected.json").read_text())
        self.manifest["recording_chains"] = [{"session_record": state, "pairs": pairs, "audit": doc["audit"]}]
        (self.root / "audit.jsonl").write_text("".join(json.dumps(event) + "\n" for event in doc["audit"]))
        self.manifest["items"].append({"seam": "C6", "kind": "audit", "path": "audit.jsonl"})

    def load(self):
        (self.root / "collected.json").write_text(json.dumps(self.manifest))
        return artifacts.load_collected(Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1))

    def add_ordinary(self):
        ttyrec, sidecar = recording_bytes(frames())
        content = {f"recordings/{SID}.ttyrec": ttyrec, f"recordings/{SID}.dir": sidecar,
                   f"frames/{SID}.bin": tap_bytes(frames())}
        with tempfile.TemporaryDirectory() as tmp:
            build(Path(tmp), content)
            self.manifest["items"] += json.loads((Path(tmp) / "collected.json").read_text())["items"]
        build(self.root, content, collected=False)
        with (self.root / "audit.jsonl").open("ab") as audit:
            audit.write(jsonl([{"ts": "2026-09-23T12:00:00Z", "user": "u", "action": "session.connect",
                                "target": "t1", "session_id": SID, "session_type": "shell"}]))

    def test_mixed_collection_grades_ordinary_session_and_chain(self):
        self.add_ordinary()
        self.assertIsInstance(self.load(), artifacts.Collected)
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        for check in ("recordings-parse", "recordings-both-directions", "recordings-match-frames-in",
                      "recordings-match-frames-out", "recordings-monotonic", "audit-session-connect",
                      "recording-chains-complete"):
            with self.subTest(check=check):
                ok, message = artifacts.grade(check, run)
                self.assertTrue(ok, message)

    def test_mixed_collection_grades_every_inherited_legacy_fixture(self):
        chain_manifest = copy.deepcopy(self.manifest)
        chain_audit = (self.root / "audit.jsonl").read_bytes()
        content = e1_files()
        # Add the inherited stale-choice evidence to the restart collection.
        path = f"recordings/{RS}.ttyrec"
        codes = f"recordings/{RS}.dir"
        recorded = bf.decode_recording(content[path], content[codes])
        recorded[-1:-1] = [bf.RecFrame(1789000102, 0, bf.BROKER, bf.broker_line("ctrl_l")),
                           bf.RecFrame(1789000102, 0, bf.IN, b"\x0c")]
        content[path], content[codes] = bf.encode_recording(recorded)
        content["audit.jsonl"] += chain_audit + jsonl([
            {"ts": "2026-09-10T00:28:22Z", "action": "session.stale_choice", "user": "u",
             "target": "t1", "session_id": RS, "session_type": "shell", "client_id": "client-ordinary",
             "choice": "ctrl_l", "cause": "gap", "gap_seq": 5}])
        build_e1(self.root, content)
        self.manifest = json.loads((self.root / "collected.json").read_text())
        self.manifest["recording_chains"] = chain_manifest["recording_chains"]
        self.manifest["items"] += [item for item in chain_manifest["items"] if item["kind"] != "audit"]
        self.assertIsInstance(self.load(), artifacts.Collected)
        fixtures, _ = load_fixtures(CONTRACT)
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        results, _ = verify._grade_all(fixtures, run, {"C6", "C8"})
        selected = [r for r in results if r.fixture.grade.startswith("artifacts:recordings-")
                    or r.fixture.grade in ("artifacts:audit-session-connect", "artifacts:audit-orphan-end",
                                          "artifacts:recording-chains-complete")
                    or r.fixture.grade == "with:recordings-broker-marker"]
        self.assertGreaterEqual(len(selected), 16)
        for result in selected:
            # A fixture published but not yet required green is SKIP by its mark alone (ruling 3B's
            # C8/recording-chain-collection-lab); every required one must pass.
            published = profiles.status(result.fixture.mark, "e4") == profiles.PUBLISHED
            with self.subTest(fixture=result.fixture.name):
                self.assertEqual(result.outcome, verify.SKIP if published else verify.PASS, result.detail)

    def test_legacy_reader_refuses_chain_pairs_even_beside_an_ordinary_recording(self):
        self.add_ordinary()
        col = self.load()
        self.assertIsInstance(col, artifacts.Collected)
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        with self.assertRaisesRegex(artifacts.Missing, "refuses a chain session's recording pairs"):
            artifacts.CHECKS["recordings-parse"](run, col)

    def test_chain_session_is_never_counted_as_an_ordinary_recording(self):
        self.add_ordinary()
        self.load()
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        ok, message = artifacts.grade("recordings-parse", run)
        self.assertTrue(ok, message)
        self.assertTrue(message.startswith("1 recordings and their sidecars"), message)
        ok, message = artifacts.grade("recordings-both-directions", run)
        self.assertTrue(ok, message)
        self.assertEqual(message, "1 of 1 recordings hold both directions")
        self.assertEqual(set(run.state["artifacts"]["collected"].chains), {"s1"})
        self.assertTrue(artifacts.grade("recording-chains-complete", run)[0])

    def test_generation_zero_chain_stays_excluded(self):
        spec = self.manifest["recording_chains"][0]
        for pair in spec["pairs"][1:]:
            for path in pair.values():
                (self.root / path).unlink()
                self.manifest["items"] = [item for item in self.manifest["items"] if item["path"] != path]
        spec["pairs"] = spec["pairs"][:1]
        spec["audit"] = spec["audit"][:1]
        spec["session_record"]["recording_next_generation"] = 1
        spec["session_record"]["recording_held"] = True
        pair = spec["pairs"][0]
        original = bf.load_recording(self.root / pair["ttyrec"], self.root / pair["sidecar"])
        spec["session_record"]["recording_committed_offset"] = len(bf.encode_recording(original[:1])[0])
        (self.root / "audit.jsonl").write_bytes(jsonl(spec["audit"]))
        self.assertIsInstance(self.load(), artifacts.Collected)
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        self.assertTrue(artifacts.grade("recording-chains-complete", run)[0])
        ok, message = artifacts.grade("recordings-parse", run)
        self.assertFalse(ok)
        self.assertIn("refuses chain sessions", message)
        self.add_ordinary()
        self.load()
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        ok, message = artifacts.grade("recordings-parse", run)
        self.assertTrue(ok, message)
        self.assertTrue(message.startswith("1 recordings and their sidecars"), message)

    def test_unlinked_continuation_is_not_an_ordinary_recording(self):
        self.add_ordinary()
        source = self.manifest["recording_chains"][0]["pairs"][1]
        for kind, suffix, key in (("recording", "ttyrec", "ttyrec"),
                                  ("recording-direction", "dir", "sidecar")):
            path = f"recordings/unused.chain/continuation-1.{suffix}"
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((self.root / source[key]).read_bytes())
            self.manifest["items"].append({"seam": "C8", "kind": kind, "path": path})
        col = self.load()
        self.assertIsInstance(col, artifacts.Collected)
        self.assertIn("recordings/unused.chain/continuation-1.ttyrec", col.orphans)
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        ok, message = artifacts.grade("recordings-parse", run)
        self.assertTrue(ok, message)
        self.assertTrue(message.startswith("1 recordings and their sidecars"), message)
        self.assertTrue(artifacts.grade("audit-session-connect", run)[0])
        self.assertTrue(artifacts.grade("recording-chains-complete", run)[0])

    def test_chain_audit_cannot_supply_legacy_session_evidence(self):
        with (self.root / "audit.jsonl").open("ab") as audit:
            audit.write(jsonl([
                {"ts": "2026-09-23T12:00:00Z", "user": "u", "action": "session.connect",
                 "target": "t1", "session_id": "s1", "session_type": "shell"},
                {"ts": "2026-09-23T12:01:00Z", "action": "session.disconnect", "session_id": "s1",
                 "session_type": "shell", "end_state": "killed", "end_reason": "orphan"}]))
        self.load()
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        for check in ("audit-session-connect", "audit-orphan-end", "recordings-end-marker-killed"):
            with self.subTest(check=check):
                self.assertFalse(artifacts.grade(check, run)[0])
        self.assertTrue(artifacts.grade("recording-chains-complete", run)[0])

    def test_chain_taps_are_excluded_only_from_legacy_checks(self):
        self.add_ordinary()
        for kind, path in (("frames", "frames/s1.bin"),
                           ("run-frames", "frames/00000000000000000001/s1.bin")):
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"torn")
            self.manifest["items"].append({"seam": "C3", "kind": kind, "path": path})
        self.load()
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        for check in ("recordings-match-frames-out", "recordings-match-frames-in"):
            ok, message = artifacts.grade(check, run)
            self.assertTrue(ok, message)
        self.assertFalse(artifacts.grade("frames-envelope", run)[0])

    def test_malformed_audit_session_id_fails_without_stopping_mixed_grading(self):
        self.add_ordinary()
        with (self.root / "audit.jsonl").open("ab") as audit:
            audit.write(jsonl([{"action": "session.connect", "session_id": []}]))
        self.assertIsInstance(self.load(), artifacts.Collected)
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        for check in ("recordings-broker-marker", "audit-valid"):
            ok, message = artifacts.grade(check, run)
            self.assertFalse(ok)
            self.assertIn("line 4", message)

    def test_mixed_collection_still_rejects_bad_ordinary_evidence(self):
        self.add_ordinary()
        self.load()
        path = self.root / f"recordings/{SID}.dir"
        original = path.read_bytes()
        path.write_bytes(original[:-1])
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        self.assertFalse(artifacts.grade("recordings-parse", run)[0])
        self.assertTrue(artifacts.grade("recording-chains-complete", run)[0])
        path.write_bytes(original)
        (self.root / f"frames/{SID}.bin").write_bytes(tap_bytes(frames()).replace(b"notes.txt", b"wrong.txt"))
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        self.assertFalse(artifacts.grade("recordings-match-frames-out", run)[0])
        (self.root / "audit.jsonl").write_bytes(jsonl(self.manifest["recording_chains"][0]["audit"]))
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        self.assertFalse(artifacts.grade("audit-session-connect", run)[0])

    def test_chain_requires_audit_log_and_matching_link(self):
        self.manifest["items"] = [item for item in self.manifest["items"] if item["kind"] != "audit"]
        self.assertIn("audit", self.load())
        audit = self.root / "audit.jsonl"
        audit.write_text(json.dumps(self.manifest["recording_chains"][0]["audit"][0]) + "\n")
        self.manifest["items"].append({"seam": "C6", "kind": "audit", "path": "audit.jsonl"})
        self.assertIn("audit", self.load())

    def test_chain_rejects_altered_audit_timestamp(self):
        events = copy.deepcopy(self.manifest["recording_chains"][0]["audit"])
        events[1]["ts"] = "2026-11-15T02:15:01Z"
        (self.root / "audit.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events))
        self.manifest["items"].append({"seam": "C6", "kind": "audit", "path": "audit.jsonl"})
        self.assertIn("audit", self.load())

    def test_omitted_extent_and_sealed_facts_fail(self):
        source = json.loads((CONTRACT / "fixtures/C6/recording-integrity-event-shape.json").read_text())
        examples = [case["doc"] for case in source["case"]["instances"]
                    if case["valid"] and case["doc"].get("detail", {}).get("kind") in ("extent", "sealed")]
        self.assertEqual(len(examples), 2)
        existing = self.manifest["recording_chains"][0]["audit"]
        for event in examples:
            with self.subTest(kind=event["detail"]["kind"]):
                (self.root / "audit.jsonl").write_text("".join(json.dumps(e) + "\n" for e in [*existing, event]))
                self.assertIn("audit facts differ", self.load())

    def test_fabricated_manifest_fact_and_torn_log_fail(self):
        audit = self.root / "audit.jsonl"
        old = audit.read_text()
        audit.write_text(json.dumps(self.manifest["recording_chains"][0]["audit"][0]) + "\n")
        self.assertIn("audit facts differ", self.load())
        audit.write_text(old.rstrip("\n"))
        self.assertIn("complete audit log", self.load())

    def test_unrelated_manifest_grader_is_not_refused(self):
        self.load()
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        ok, message = artifacts.grade("audit-valid", run)
        self.assertTrue(ok, message)

    def test_complete_chain_and_legacy_refusal(self):
        result = self.load()
        self.assertIsInstance(result, artifacts.Collected, result)
        self.assertEqual(result.chains["s1"].value, (2, 2))
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        self.assertTrue(artifacts.grade("recording-chains-complete", run)[0])
        self.assertFalse(artifacts.grade("recordings-parse", run)[0])

    def test_original_reference_differs_from_collected_path(self):
        spec = self.manifest["recording_chains"][0]
        old = spec["session_record"]["recording_path"]
        original = "store/recordings/s1.ttyrec"
        spec["session_record"]["recording_path"] = original
        for event in spec["audit"]:
            if event["recording_path"] == old:
                event["recording_path"] = original
            if event["detail"].get("previous_path") == old:
                event["detail"]["previous_path"] = original
        (self.root / "audit.jsonl").write_text("".join(json.dumps(event) + "\n" for event in spec["audit"]))
        result = self.load()
        self.assertIsInstance(result, artifacts.Collected, result)
        self.assertEqual(result.chains["s1"].value, (2, 2))

    def test_spent_generation_is_complete_and_missing_notice_fails(self):
        # generation 1 spent, chain 0 -> 2, next generation 3: the gap is not incompleteness
        spec = self.manifest["recording_chains"][0]
        gen2_path = "recordings/s1.chain/continuation-2.ttyrec"
        gen2_side = gen2_path.removesuffix(".ttyrec") + ".dir"
        src = spec["pairs"][1]
        (self.root / gen2_path).write_bytes((self.root / src["ttyrec"]).read_bytes())
        (self.root / gen2_side).write_bytes((self.root / src["sidecar"]).read_bytes())
        self.manifest["items"].append({"seam": "C8", "kind": "recording", "path": gen2_path})
        self.manifest["items"].append({"seam": "C8", "kind": "recording-direction", "path": gen2_side})
        spec["pairs"] = [spec["pairs"][0], {"ttyrec": gen2_path, "sidecar": gen2_side}]
        link = spec["audit"][1]
        link["detail"]["generation"] = 2
        link["detail"]["key"] = "ri1:s1:c:2"
        link["detail"]["continuation_path"] = gen2_path
        spec["session_record"]["recording_next_generation"] = 3
        (self.root / "audit.jsonl").write_text("".join(json.dumps(e) + "\n" for e in spec["audit"]))
        result = self.load()
        self.assertIsInstance(result, artifacts.Collected, result)
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        self.assertTrue(artifacts.grade("recording-chains-complete", run)[0])

    def test_missing_linked_pair_fails_closed(self):
        # the link names generation 2, but its pair is not collected: fails closed
        spec = self.manifest["recording_chains"][0]
        gen2_path = "recordings/s1.chain/continuation-2.ttyrec"
        link = spec["audit"][1]
        link["detail"]["generation"] = 2
        link["detail"]["key"] = "ri1:s1:c:2"
        link["detail"]["continuation_path"] = gen2_path
        spec["pairs"] = [spec["pairs"][0]]
        spec["session_record"]["recording_next_generation"] = 3
        (self.root / "audit.jsonl").write_text("".join(json.dumps(e) + "\n" for e in spec["audit"]))
        result = self.load()
        self.assertIsInstance(result, str, result)  # the walk names generation 2; it is missing, so fails closed
        self.assertIn("s1", result)

    def test_orphan_continuation_is_reported_and_unused(self):
        # generation 1 present on disk with no link to it: reported as an orphan, never used
        spec = self.manifest["recording_chains"][0]
        gen2_path = "recordings/s1.chain/continuation-2.ttyrec"
        gen2_side = gen2_path.removesuffix(".ttyrec") + ".dir"
        src = spec["pairs"][1]
        (self.root / gen2_path).write_bytes((self.root / src["ttyrec"]).read_bytes())
        (self.root / gen2_side).write_bytes((self.root / src["sidecar"]).read_bytes())
        self.manifest["items"].append({"seam": "C8", "kind": "recording", "path": gen2_path})
        self.manifest["items"].append({"seam": "C8", "kind": "recording-direction", "path": gen2_side})
        spec["pairs"] = [spec["pairs"][0], {"ttyrec": gen2_path, "sidecar": gen2_side}]
        link = spec["audit"][1]
        link["detail"]["generation"] = 2
        link["detail"]["key"] = "ri1:s1:c:2"
        link["detail"]["continuation_path"] = gen2_path
        spec["session_record"]["recording_next_generation"] = 3
        (self.root / "audit.jsonl").write_text("".join(json.dumps(e) + "\n" for e in spec["audit"]))
        result = self.load()
        self.assertIsInstance(result, artifacts.Collected, result)
        self.assertIn("recordings/s1.chain/continuation-1.ttyrec", result.orphans)
        walked = [e.path for e in result.chains["s1"].evidence]
        self.assertNotIn("recordings/s1.chain/continuation-1.ttyrec", walked)
        run = Run(CONTRACT, Registry.from_tree(CONTRACT), "e4", None, self.root, None, 1)
        self.assertTrue(artifacts.grade("recording-chains-complete", run)[0])

    def test_missing_metadata_and_unlisted_pair_fail(self):
        del self.manifest["recording_chains"]
        self.assertIn("lacks complete chain metadata", self.load())
        self.manifest["recording_chains"] = [{"session_record": {}, "pairs": [], "audit": []}]
        self.assertIn("breaks its schema", self.load())

    def test_unlisted_continuation_and_audit_facts_do_not_become_legacy(self):
        del self.manifest["recording_chains"]
        self.manifest["items"] = [item for item in self.manifest["items"] if ".chain/" not in item["path"]]
        self.assertIn("lacks complete chain metadata", self.load())
        for path in (self.root / "recordings/s1.chain").iterdir():
            path.unlink()
        audit = self.root / "audit.jsonl"
        event = json.loads((CONTRACT / "fixtures/C8/terminal-continuation-chain.json").read_text())["case"]["instances"][0]["doc"]["audit"][1]
        audit.write_text(json.dumps(event) + "\n")
        self.manifest["items"].append({"seam": "C6", "kind": "audit", "path": "audit.jsonl"})
        self.assertIn("without complete chain metadata", self.load())

    def test_held_final_pair_and_omitted_audit_fact_fail(self):
        spec = self.manifest["recording_chains"][0]
        spec["session_record"]["recording_held"] = True
        self.assertIn("held pair lacks a quarantine notice", self.load())
        spec["session_record"]["recording_held"] = False
        event = copy.deepcopy(spec["audit"][0])
        event["detail"]["baseline_seq"] = 99
        event["detail"]["key"] = "ri1:s1:u:99:1"
        audit = self.root / "audit.jsonl"
        audit.write_text("".join(json.dumps(e) + "\n" for e in [*spec["audit"], event]))
        self.assertIn("audit", self.load())

    def test_quarantined_original_cannot_be_graded_as_legacy(self):
        event = self.manifest["recording_chains"][0]["audit"][0]
        del self.manifest["recording_chains"]
        self.manifest["items"] = [item for item in self.manifest["items"] if ".chain/" not in item["path"]]
        for path in (self.root / "recordings/s1.chain").iterdir():
            path.unlink()
        (self.root / "audit.jsonl").write_text(json.dumps(event) + "\n")
        self.manifest["items"].append({"seam": "C6", "kind": "audit", "path": "audit.jsonl"})
        self.assertIn("without complete chain metadata", self.load())

    def test_login_answer_in_continuation_sidecar_is_detected(self):
        path = self.root / self.manifest["recording_chains"][0]["pairs"][1]["sidecar"]
        path.write_bytes(b"\x07")
        self.assertIn("login answer", self.load())
