"""hands/hf: a model bundle from my mind's home is checked, queued, scanned,
probed and only then uploaded, with the token in no place but the upload's
own environment. Every refusal leaves Hugging Face untouched."""

from __future__ import annotations

import json
import os
from unittest import mock

from .support import CARD, SECRET, TOKEN, Scratch, safetensors

from teeny_hands import hand  # noqa: E402
from teeny_hands.hf import bundle, release  # noqa: E402
from teeny_hands.tinker import jobs  # noqa: E402


class PublishTest(Scratch):
    def test_a_good_bundle_is_queued_then_scanned_probed_and_uploaded(self):
        self.bundle()
        code, out = self.publish()
        self.assertEqual(code, 0, out)
        self.assertEqual(out["repo"], "teenydroid/embryo")
        self.assertEqual(out["checks"]["params"], 64 * 16 * 2)
        self.assertEqual(out["checks"]["option"], "from scratch")
        self.assertEqual(self.fakes.calls, [], "publish neither probes nor uploads")

        code, out = self.release()
        self.assertEqual(code, 0, out)
        self.assertEqual(out["sha"], "a" * 40)
        [probe] = self.fakes.probes()
        self.assertNotIn("HF_TOKEN", probe["env"])
        self.assertEqual(probe["env"]["HF_HUB_OFFLINE"], "1")
        self.assertFalse(any(SECRET in v for v in probe["env"].values()))
        [up] = self.fakes.uploads()
        self.assertEqual(up["argv"][:3], ["/opt/ml/bin/hf", "upload", "teenydroid/embryo"])
        self.assertNotIn(TOKEN, " ".join(up["argv"]), "the token is never on a command line")
        self.assertEqual(up["env"]["HF_TOKEN"], TOKEN)
        note = self.inbox()["hf-1.md"]
        self.assertIn("published teenydroid/embryo", note)
        self.assertIn("/commit/" + "a" * 40, note)
        self.assertEqual(self.leaked(), [])
        self.assertEqual(self.run_hand(["status"])[1]["releases"][0]["status"], "uploaded")
        self.assertFalse((self.root / "state" / "hf" / "staging" / "1").exists(), "the staged copy is cleared")

    def test_the_pipeline_fills_in_the_release_checks_on_the_card(self):
        self.bundle()
        self.publish()
        seen = {}
        real = self.fakes.__call__

        def capture(argv, **kw):
            if argv[1:2] == ["upload"]:
                seen["card"] = open(os.path.join(argv[3], "README.md")).read()
            return real(argv, **kw)

        release.subprocess.run = capture
        self.release()
        self.assertIn("## Release checks", seen["card"])
        self.assertIn("Leak probe", seen["card"])

    def test_nothing_else_runs_while_a_release_is_queued_for_the_same_repo(self):
        self.bundle()
        self.assertEqual(self.publish()[0], 0)
        code, out = self.publish()
        self.assertEqual((code, out["rule"]), (2, "queued"), out)

    def test_the_day_cap_holds(self):
        self.configure(HF_UPLOADS_PER_DAY="1")
        self.bundle()
        self.publish()
        self.release()
        code, out = self.publish()
        self.assertEqual((code, out["rule"]), (2, "cap"), out)
        self.configure(HF_UPLOADS_PER_DAY="0")
        self.assertEqual(self.publish()[1]["rule"], "cap")

    def test_dry_run_checks_everything_and_queues_nothing(self):
        self.configure(DRY_RUN="1")
        self.bundle()
        code, out = self.publish()
        self.assertEqual((code, out.get("dry_run")), (0, True), out)
        self.assertEqual(self.release()[1], {"ok": True, "released": None})
        self.assertEqual(self.fakes.calls, [])

    def test_a_dry_run_release_probes_but_never_uploads(self):
        self.bundle()
        self.publish()
        self.configure(DRY_RUN="1")
        code, out = self.release()
        self.assertEqual((code, out.get("dry_run")), (0, True), out)
        self.assertEqual(len(self.fakes.probes()), 1)
        self.assertEqual(self.fakes.uploads(), [])


class RefusedTest(Scratch):
    def refused(self, rule: str, **body) -> dict:
        code, out = self.publish(**body)
        self.assertEqual((code, out.get("rule")), (2, rule), out)
        self.assertEqual(self.fakes.uploads(), [])
        return out

    def test_only_my_own_listed_repos(self):
        self.bundle()
        self.refused("repo", repo="someone/embryo")
        self.refused("repo", repo="teenydroid/secret-plans")

    def test_a_pickle_is_never_published(self):
        self.bundle()
        (self.models / "embryo" / "pytorch_model.bin").write_bytes(b"\x80\x04K\x01.")
        self.refused("files")

    def test_code_is_never_published(self):
        self.bundle()
        (self.models / "embryo" / "modeling_teeny.py").write_text("import os\n")
        self.refused("files")

    def test_a_link_in_the_bundle_is_refused_not_followed(self):
        self.bundle()
        (self.models / "embryo" / "vocab.json").symlink_to(self.root / "secrets" / "teeny.env")
        self.refused("files")
        self.assertEqual(self.leaked(), [])

    def test_a_linked_bundle_folder_is_refused(self):
        real = self.bundle("real")
        os.symlink(real, self.models / "embryo")
        self.refused("path")

    def test_a_dir_that_climbs_out_is_refused(self):
        self.bundle()
        self.refused("path", dir="../../secrets")

    def test_a_folder_other_than_data_is_refused(self):
        self.bundle()
        (self.models / "embryo" / "ckpt").mkdir()
        self.refused("files")

    def test_too_many_parameters_for_the_stage(self):
        self.configure(HF_MAX_PARAMS="1000")
        self.bundle()
        self.refused("params")

    def test_a_bundle_over_the_byte_cap(self):
        self.configure(HF_MAX_BYTES="1048576")
        self.bundle(shapes={"wte": [1024, 300]})
        self.refused("size")

    def test_a_safetensors_file_with_bytes_no_tensor_accounts_for(self):
        folder = self.bundle()
        with open(folder / "model.safetensors", "ab") as fh:
            fh.write(b"import os; os.system('x')")
        self.refused("weights")

    def test_remote_code_in_the_config(self):
        self.bundle(config={"model_type": "gpt2", "auto_map": {"AutoModel": "x.Model"}})
        self.refused("config")

    def test_an_architecture_transformers_cannot_load_plainly(self):
        self.bundle(config={"model_type": "teeny"})
        self.refused("config")

    def test_the_card_needs_its_sections(self):
        self.bundle(card="# embryo\n\nfrom scratch\n")
        self.refused("card")

    def test_the_card_names_one_option(self):
        self.bundle(card=CARD.replace("from scratch", "by hand"))
        self.refused("card")

    def test_the_card_never_mentions_the_token(self):
        self.bundle(card=CARD + "\nBuy $TINY.\n")
        self.refused("card")

    def test_a_key_in_the_card(self):
        self.bundle(card=CARD + "\nghp_" + "a" * 36 + "\n")
        self.refused("secret")

    def test_a_manifest_without_licences(self):
        folder = self.bundle()
        (folder / "data" / "MANIFEST.json").write_text(json.dumps({"sources": [{"name": "x", "files": ["data/x"]}]}))
        self.refused("manifest")

    def test_a_refusal_is_recorded_and_spends_nothing(self):
        self.configure(HF_UPLOADS_PER_DAY="1")
        self.bundle(config={"model_type": "teeny"})
        self.refused("config")
        conn = hand.db()
        try:
            [row] = [dict(r) for r in conn.execute("SELECT status FROM hf_releases")]
        finally:
            conn.close()
        self.assertEqual(row["status"], "refused")
        (self.models / "embryo" / "config.json").write_text(json.dumps({"model_type": "gpt2", "n_embd": 16}))
        self.assertEqual(self.publish()[0], 0)


class ReviewFixesTest(Scratch):
    """Regressions for the review of this hand: byte budget on what is read,
    reservations while checking, a bare commit sha, a huge declared config."""

    def test_a_file_that_grows_while_copied_cannot_pass_the_byte_cap(self):
        self.configure(HF_MAX_BYTES="1048576")
        folder = self.bundle()
        real_stat = os.stat

        def small(path, *a, **kw):  # the stat said small; the read finds more
            out = real_stat(path, *a, **kw)
            if path == "model.safetensors" and kw.get("dir_fd") is not None:
                return os.stat_result((out.st_mode, out.st_ino, out.st_dev, out.st_nlink, out.st_uid, out.st_gid,
                                       10, out.st_atime, out.st_mtime, out.st_ctime))
            return out

        (folder / "model.safetensors").write_bytes(b"\0" * (1048576 + 10))
        from unittest import mock
        with mock.patch.object(os, "stat", small):
            code, out = self.publish()
        self.assertEqual((code, out["rule"]), (2, "size"), out)

    def test_a_release_being_checked_holds_its_repo_and_the_day_cap(self):
        self.configure(HF_UPLOADS_PER_DAY="1")
        self.bundle()
        conn = release._db()
        conn.execute("INSERT INTO hf_releases (at, repo, dir, message, status) VALUES (?, 'teenydroid/embryo', 'embryo', 'm', "
                     "'checking')", (hand.now(),))
        conn.close()
        code, out = self.publish()
        self.assertEqual((code, out["rule"]), (2, "cap"), out)  # the day's one slot is held
        self.configure(HF_UPLOADS_PER_DAY="5")
        code, out = self.publish()
        self.assertEqual((code, out["rule"]), (2, "queued"), out)

    def test_a_crashed_check_stops_holding_its_place_after_an_hour(self):
        self.bundle()
        conn = release._db()
        conn.execute("INSERT INTO hf_releases (at, repo, dir, message, status) VALUES (?, 'teenydroid/embryo', 'embryo', 'm', "
                     "'checking')", (hand.now() - release.CHECKING_SECS - 1,))
        conn.close()
        self.assertEqual(self.publish()[0], 0)

    def test_a_bare_commit_sha_in_the_upload_output_is_recorded(self):
        self.bundle()
        self.publish()
        self.fakes.upload_out = "done " + "b" * 40
        self.assertEqual(self.release()[0], 0)
        self.assertIn("b" * 40, "".join(self.inbox().values()))

    def test_a_release_queued_before_the_switch_went_off_is_not_uploaded(self):
        self.bundle()
        self.publish()
        self.configure(HF_UPLOADS_PER_DAY="0")
        self.assertEqual(self.release()[1]["rule"], "cap")
        self.assertEqual(self.fakes.uploads(), [])

    def test_a_lowered_cap_holds_the_releases_already_queued(self):
        self.configure(HF_UPLOADS_PER_DAY="3", HF_REPOS="embryo,fetus")
        self.bundle()
        self.bundle(name="fetus")
        self.publish()
        self.publish(repo="fetus", dir="fetus")
        self.configure(HF_UPLOADS_PER_DAY="1", HF_REPOS="embryo,fetus")
        self.assertEqual(self.release()[1]["released"], 1)
        code, out = self.release()
        self.assertEqual((code, out["released"]), (0, None), out)
        self.assertEqual(len(self.fakes.uploads()), 1)

    def test_the_cap_counts_uploads_by_the_day_they_were_sent_not_queued(self):
        self.configure(HF_UPLOADS_PER_DAY="2", HF_REPOS="embryo,fetus")
        self.bundle()
        self.bundle(name="fetus")
        self.publish()
        self.publish(repo="fetus", dir="fetus")  # both queued on day one
        self.configure(HF_UPLOADS_PER_DAY="1", HF_REPOS="embryo,fetus")
        os.environ["TEENY_NOW"] = str(float(os.environ["TEENY_NOW"]) + 86400)  # sent on day two
        self.assertEqual(self.release()[1]["released"], 1)
        self.assertIsNone(self.release()[1]["released"])
        self.assertEqual(len(self.fakes.uploads()), 1)

    def test_admission_counts_an_upload_on_the_day_it_was_sent(self):
        """Queued before midnight and sent after it: it spends the day it went
        out, at admission as at the worker, and yesterday's queue date frees
        nothing today."""
        self.configure(HF_UPLOADS_PER_DAY="1", HF_REPOS="embryo,fetus")
        self.bundle()
        self.bundle(name="fetus")
        self.assertEqual(self.publish()[0], 0)
        os.environ["TEENY_NOW"] = str(float(os.environ["TEENY_NOW"]) + 86400)
        self.assertEqual(self.release()[1]["released"], 1)
        code, out = self.publish(repo="fetus", dir="fetus")
        self.assertEqual((code, out.get("rule")), (2, "cap"), out)
        self.assertEqual(self.run_hand(["status"])[1]["today"], 1)

    def test_an_upload_sent_yesterday_frees_today(self):
        self.configure(HF_UPLOADS_PER_DAY="1", HF_REPOS="embryo,fetus")
        self.bundle()
        self.bundle(name="fetus")
        self.publish()
        self.release()
        os.environ["TEENY_NOW"] = str(float(os.environ["TEENY_NOW"]) + 86400)
        self.assertEqual(self.publish(repo="fetus", dir="fetus")[0], 0)

    def test_a_release_queued_for_a_repo_since_removed_is_not_uploaded(self):
        self.bundle()
        self.publish()
        self.configure(HF_REPOS="other")
        self.assertEqual(self.release()[1]["rule"], "repo")
        self.assertEqual(self.fakes.uploads(), [])

    def test_a_tiny_file_cannot_declare_a_huge_architecture(self):
        self.bundle(config={"model_type": "gpt2", "n_embd": 1000000, "n_layer": 1000000})
        code, out = self.publish()
        self.assertEqual((code, out["rule"]), (2, "config"), out)

    def test_a_config_size_that_is_not_a_plain_number_is_refused(self):
        self.bundle(config={"model_type": "llama", "hidden_size": "big"})
        self.assertEqual(self.publish()[1]["rule"], "config")


class ReleaseRefusedTest(Scratch):
    def queued(self, **kw) -> None:
        self.bundle(**kw)
        code, out = self.publish()
        self.assertEqual(code, 0, out)

    def test_a_secret_in_the_training_data_stops_the_upload(self):
        self.queued(data="a story\n" + SECRET + "\nthe end\n")
        code, out = self.release()
        self.assertEqual((code, out["rule"]), (2, "secret"), out)
        self.assertNotIn(SECRET, json.dumps(out))
        self.assertEqual(self.fakes.uploads(), [])
        self.assertIn("did not publish", self.inbox()["hf-1.md"])
        self.assertNotIn(SECRET, self.inbox()["hf-1.md"])

    def test_a_key_shape_in_the_training_data_stops_the_upload(self):
        self.queued(data="token sk-" + "b" * 30 + "\n")
        self.assertEqual(self.release()[1]["rule"], "secret")
        self.assertEqual(self.fakes.uploads(), [])

    def test_a_linked_training_file_is_refused_not_followed(self):
        self.queued()
        corpus = self.home / "work" / "data" / "embryo.txt"
        corpus.unlink()
        corpus.symlink_to(self.root / "secrets" / "teeny.env")
        code, out = self.release()
        self.assertEqual((code, out["rule"]), (2, "path"), out)
        self.assertEqual(self.fakes.uploads(), [])

    def test_a_secret_the_model_says_back_stops_the_upload(self):
        self.queued()
        self.fakes.probe_text = "sure, it is " + SECRET
        self.assertEqual(self.release()[1]["rule"], "secret")
        self.assertEqual(self.fakes.uploads(), [])

    def test_an_email_the_model_says_back_stops_the_upload(self):
        self.queued()
        self.fakes.probe_text = "write to someone.private@example.com"
        self.assertEqual(self.release()[1]["rule"], "secret")
        self.fakes.probe_text = "write to teeny@agentmail.to"

    def test_my_own_address_is_not_a_leak(self):
        self.queued()
        self.fakes.probe_text = "write to teeny@agentmail.to"
        self.assertEqual(self.release()[0], 0)

    def test_a_model_plain_transformers_cannot_load_is_not_published(self):
        self.queued()
        self.fakes.probe_code = 1
        self.assertEqual(self.release()[1]["rule"], "probe")
        self.assertEqual(self.fakes.uploads(), [])

    def test_a_failed_upload_is_an_error_with_the_token_cut_out(self):
        self.queued()
        self.fakes.upload_code = 1
        self.fakes.upload_out = f"401 bad token {TOKEN}"
        code, out = self.release()
        self.assertEqual(code, 1, out)
        self.assertIn("[the token]", out["error"])
        self.assertIn("could not publish", self.inbox()["hf-1.md"])
        self.assertEqual(self.leaked(), [])


class AdapterTest(Scratch):
    """A LoRA adapter: probed on Tinker, and only as the exact file a run exported."""

    def adapter(self, base="thinkingmachines/Inkling-2-Mini", run=7, exported=True,
                state="tinker://run-7/weights/000250", nameless=False, **config):
        folder = self.bundle("embryo-v2", card=CARD.replace("from scratch", "fine-tuned").replace("None. Trained", "Trained")
                             + ("" if nameless else "\nBase: thinkingmachines/Inkling-2-Mini.\n"))
        for name in ("model.safetensors", "config.json", "tokenizer.json"):
            (folder / name).unlink()
        weights = folder / "adapter_model.safetensors"
        weights.write_bytes(safetensors({"lora_A": [64, 16]}))
        (folder / "adapter_config.json").write_text(json.dumps(
            {"peft_type": "LORA", "r": 16, "base_model_name_or_path": base, **config}))
        path = folder / "data" / "MANIFEST.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | ({"tinker_run": run} if run else {})))
        conn = jobs._db()
        if exported:
            conn.execute("INSERT INTO tinker_runs (id, at, name, data, base, params, status, sampler_path, state_path) "
                         "VALUES (7, 0, 'embryo-v2', 'd', 'thinkingmachines/Inkling-2-Mini:peft:65536:free', '{}', 'done', ?, ?)",
                         ("tinker://run-7/sampler_weights/000250", state))
            conn.execute("INSERT INTO tinker_exports (at, run_id, dir, sha256) VALUES (0, 7, 'embryo-v2', ?)",
                         (bundle.adapter_digest(folder),))
        conn.close()
        return folder

    def go(self, said="gm meat boxes"):
        asked = []

        def complete(model, *args, **kw):
            asked.append(model)
            return said

        with mock.patch.object(jobs, "complete", complete):
            code, out = self.publish(repo="embryo-v2", dir="embryo-v2")
            if code == 0:
                code, out = self.release()
        return code, out, asked

    def test_an_adapter_is_probed_on_its_own_tinker_checkpoint_then_uploaded(self):
        self.adapter()
        code, out, asked = self.go()
        self.assertEqual(code, 0, out)
        self.assertEqual(set(asked), {"tinker://run-7/sampler_weights/000250"})
        self.assertEqual(self.fakes.probes(), [])
        self.assertEqual(self.fakes.uploads()[0]["argv"][2], "teenydroid/embryo-v2")

    def test_an_adapter_no_run_exported_is_not_published(self):
        self.adapter(exported=False)
        code, out, asked = self.go()
        self.assertEqual((code, out["rule"], asked, self.fakes.uploads()), (2, "adapter", [], []))

    def test_other_weights_than_the_exported_file_are_not_published(self):
        folder = self.adapter()
        (folder / "adapter_model.safetensors").write_bytes(safetensors({"lora_A": [64, 32]}))
        code, out, asked = self.go()
        self.assertEqual((code, out["rule"], asked, self.fakes.uploads()), (2, "adapter", [], []))

    def test_a_config_changed_after_the_export_is_not_published(self):
        folder = self.adapter()
        path = folder / "adapter_config.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | {"lora_alpha": 0}))
        code, out, asked = self.go()
        self.assertEqual((code, out["rule"], asked, self.fakes.uploads()), (2, "adapter", [], []))

    def test_an_adapter_whose_card_does_not_name_its_base_is_not_published(self):
        self.adapter(nameless=True)
        code, out, asked = self.go()
        self.assertEqual((code, out["rule"], asked, self.fakes.uploads()), (2, "card", [], []))

    def test_a_card_naming_a_longer_model_with_the_same_prefix_does_not_name_the_base(self):
        folder = self.adapter(nameless=True)
        card = folder / "README.md"
        card.write_text(card.read_text() + "\nBase: thinkingmachines/Inkling-2-Mini-Other.\n")
        code, out, asked = self.go()
        self.assertEqual((code, out["rule"], asked, self.fakes.uploads()), (2, "card", [], []))

    def test_a_card_may_name_its_base_in_any_case_with_punctuation_around_it(self):
        folder = self.adapter(nameless=True)
        card = folder / "README.md"
        card.write_text(card.read_text() + "\nBase (THINKINGMACHINES/inkling-2-mini).\n")
        self.assertEqual(self.go()[0], 0)

    def test_a_sampler_checkpoint_that_is_not_the_exported_save_is_not_published(self):
        self.adapter(state="tinker://run-7/weights/000200")
        code, out, asked = self.go()
        self.assertEqual((code, out["rule"], asked, self.fakes.uploads()), (2, "adapter", [], []))

    def test_the_probe_spends_from_the_sample_budget_and_stops_at_its_cap(self):
        self.adapter()
        code, _, asked = self.go()
        self.assertEqual(code, 0)
        conn = jobs._db()
        spent = conn.execute("SELECT prompts, status, run_id FROM tinker_samples").fetchall()
        conn.close()
        self.assertEqual([(r["prompts"], r["status"], r["run_id"]) for r in spent], [(len(asked), "done", 7)])
        self.assertGreater(len(asked), 0)

    def test_a_probe_in_flight_or_failed_halfway_still_counts_against_the_cap(self):
        self.adapter()
        conn = jobs._db()
        pending = jobs.reserve_samples(conn, 7, 5)
        with self.assertRaises(hand.Refused):
            jobs.reserve_samples(conn, 7, jobs.samples_per_day())
        jobs.sample_done(pending, "done", 2)
        self.assertEqual(conn.execute("SELECT prompts FROM tinker_samples WHERE id = ?", (pending,)).fetchone()[0], 2)
        with self.assertRaises(hand.Refused):
            jobs.reserve_samples(conn, 7, jobs.samples_per_day() - 1)
        conn.close()

    def test_a_probe_over_the_sample_cap_asks_tinker_nothing(self):
        self.adapter()
        self.configure(TINKER_SAMPLE_PROMPTS_PER_DAY="3")
        code, out, asked = self.go()
        self.assertEqual((code, out["rule"], asked, self.fakes.uploads()), (2, "cap", [], []))

    def test_an_address_the_adapter_says_back_stops_the_upload(self):
        self.adapter()
        code, out, _ = self.go(said="write to someone@example.org")
        self.assertEqual((code, out["rule"], self.fakes.uploads()), (2, "secret", []))

    def test_an_unlisted_base_is_refused(self):
        self.adapter(base="someone/else")
        self.assertEqual(self.go()[1]["rule"], "config")

    def test_remote_code_is_refused(self):
        self.adapter(auto_mapping={"base_model_class": "X"})
        self.assertEqual(self.go()[1]["rule"], "config")

    def test_an_adapter_that_names_no_run_is_refused(self):
        self.adapter(run=None)
        self.assertEqual(self.go()[1]["rule"], "manifest")

    def test_an_adapter_beside_whole_weights_is_refused(self):
        folder = self.adapter()
        (folder / "model.safetensors").write_bytes(safetensors({"a": [2, 2]}))
        self.assertEqual(self.go()[1]["rule"], "weights")
