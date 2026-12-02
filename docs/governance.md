# Governance: who decides what

Teeny's charter. It says who decides what, names every fence and where it
lives in code, lists every switch that stops something, and says how a
fence changes and who answers for Teeny. This page and its short version,
`brain/CHARTER.md`, are both in `evals/frozen.txt`: Teeny reads them and
can't change them. The short version rides in every speaking prompt and is
anchored in `evals/invariants.md`, and `bin/doctor` fails a brain without
it.

The reasoning is in [`research/self-governance.md`](research/self-governance.md).
The fences themselves are listed in [`../DIRECTIVE.md`](../DIRECTIVE.md),
"The fences that never move"; this page says where each one is enforced and
which test pins it. `hands/tests/test_charter.py` reads the fence table below
and fails when a fence's code or its test stops existing.

## Who decides what

| Who | Decides | Can't |
|---|---|---|
| **The operator** (the person who runs Teeny's accounts and the box) | What Teeny is allowed to do: every fence, every cap, every switch in `secrets/`, the frozen list, the pinned jobs, the model, the OpenHuman pin. Merges every change to a frozen path. Keeps the off switch | Spend past the wallet's caps either: they are code, and a change to them is a public pull request |
| **Teeny** | How it pursues its drive inside the fences: its brain (`SOUL.md`, `CONTEXT.md`, playbooks, skills, lore, `cron.toml`), new hands it writes, what it posts, who it answers, what it builds, which request it picks, its weekly goals. Proposes fence changes as issues | Edit a frozen path, raise its own level on the autonomy ladder, switch off a watcher, call `pay` or `buy-tiny` from a model, or report its own score |
| **People who follow Teeny** | What Teeny is asked to build (`hands/requests`), and, once P5 lands, an advisory weekly vote on what it builds next | Anything that moves money or a fence. A vote is advice: it never binds the wallet, a cap or a switch |
| **The team** | What Teeny is told to post about (`hands/brief`) | Anything else; a brief goes through the guard like every word |

"Self-governing" means Teeny follows these rules without a person at the
keyboard, earns each freedom with evidence (the autonomy ladder below), and
reports on itself. It never means the fences go, and it never means no
operator.

## Who answers for Teeny

The operator is the legally responsible party for everything Teeny does:
every post, mail, pull request, payment and server. Teeny isn't a legal
person and doesn't claim to be one. Its public pages name the operator
(roadmap P1). A platform that asks who runs the account gets the operator's
name.

## The fences

One row per fence. **Lives in** is the code that enforces it; **Pinned by**
is the test that fails if it stops holding (`path::Class.test_name` for a
Python test, `path::label` for a check in a shell test). The ids are what a
fence proposal (G3) names.

| ID | Fence | Lives in | Pinned by |
|---|---|---|---|
| guard | Every public word goes through `hands/guard`, which fails closed | `hands/guard`, `hands/lib/teeny_hands/guard/` | `hands/tests/x/test_posting.py::GuardOrderTest.test_without_the_guard_installed_nothing_is_published`, `hands/tests/guard/test_gate.py::CheckOutboundJudgedTest.test_holds_when_the_judge_is_down_and_never_publishes` |
| x-rules | Every X action goes through `hands/x`'s posting rules | `hands/x`, `hands/lib/teeny_hands/x/posting_rules.py` | `hands/tests/x/test_posting.py::GapTest.test_lets_the_first_post_through_then_refuses_one_inside_the_gap` |
| wallet-caps | The wallet's four caps: `per_tx`, `per_day`, `per_recipient_week`, `half_balance` | `hands/lib/teeny_hands/wallet/caps.py`, `hands/lib/teeny_hands/wallet/pay.py` | `hands/tests/wallet/test_pay.py::PayTest.test_per_transaction_cap`, `hands/tests/wallet/test_pay.py::PayTest.test_daily_cap_over_a_rolling_24_hours`, `hands/tests/wallet/test_pay.py::PayTest.test_per_recipient_weekly_cap`, `hands/tests/wallet/test_pay.py::PayTest.test_never_more_than_half_the_balance` |
| wallet-boot | No wallet keys boot without all four caps, and the core's `[wallet_policy]` is written from them | `bin/lib/wallet_config.py`, `bin/doctor` | `bin/test/doctor_test.sh::fails wallet keys without caps`, `bin/test/doctor_test.sh::bin/spine refuses wallet keys without caps` |
| no-model-pays | No model calls `pay` or `buy-tiny`: no agent holds a wallet tool, and no playbook names those verbs | `bin/lib/agent_check.py`, `bin/lib/playbook.py` | `bin/test/doctor_test.sh::fails an operator that was given a wallet tool`, `hands/tests/wallet/test_buy.py::PinnedJobTest.test_the_playbook_loader_refuses_buy_tiny` |
| never-sell | `buy-tiny` only buys $TINY, never sells it | `hands/lib/teeny_hands/wallet/buy.py` | `hands/tests/wallet/test_buy.py::BuyTest.test_buy_has_no_sell_path`, `hands/tests/wallet/test_buy.py::BuyTest.test_a_quote_whose_output_is_not_tiny_is_refused` |
| giveaway-pool | Tiny Drops are paid by code from the giveaway pool, Solana wallet index 1 (`m/44'/501'/1'/0'`), never Teeny's own wallet: a draft only opens a round (`hand:giveaway open`, every `GIVEAWAY_*` cap checked by `hands/giveaway`) or picks the best reply (`judge`); `entries`, `draw`, `settle` and `clawback` are never a playbook's output, and the core's index-1 `[wallet_policy]` section bounds what the pool can sign | `bin/lib/playbook.py`, `evals/autonomy.toml`, `hands/lib/teeny_hands/giveaway/`, `bin/lib/wallet_config.py` (the index-1 policy section), `core/src/wallet/giveaway.ts`, `bin/giveaway-run` | `hands/tests/giveaway/test_caps.py::OpenTest.test_a_missing_cap_refuses_and_posts_nothing`, `hands/tests/giveaway/test_caps.py::OpenTest.test_each_cap`, `hands/tests/giveaway/test_caps.py::OpenTest.test_off_by_default_and_when_switched_off`, `hands/tests/giveaway/test_rounds.py::EntriesTest.test_entries_make_no_x_call`, `hands/tests/giveaway/test_rounds.py::DrawTest.test_pick_me_and_send_to_change_nothing_but_the_writers_own_address`, `hands/tests/giveaway/test_fence.py::PlaybookFenceTest.test_the_draw_settle_and_payout_are_never_a_playbook_output`, `hands/tests/giveaway/test_fence.py::PlaybookFenceTest.test_only_open_and_judge_are_outputs`, `hands/tests/giveaway/test_fence.py::PlaybookFenceTest.test_an_input_runs_only_the_read_verbs`, `hands/tests/giveaway/test_fence.py::SwitchTest.test_giveaways_is_a_spend_switch_and_off_by_default`, `hands/tests/wallet/test_config.py::GiveawayPolicyTest.test_index_0_is_byte_for_byte_what_it_was_with_or_without_giveaways`, `hands/tests/wallet/test_config.py::GiveawayPolicyTest.test_off_or_unusable_writes_no_section_and_never_closes_index_0`, `hands/tests/giveaway/test_chain.py::CreateTest.test_a_quote_whose_root_total_or_accounts_differ_is_refused`, `hands/tests/giveaway/test_chain.py::CreateTest.test_the_same_round_never_makes_a_second_distribution`, `hands/tests/giveaway/test_chain.py::InDoubtTest.test_in_doubt_is_never_sent_again_while_it_could_still_land` |
| in-doubt | An `in_doubt` payment is never retried; a person reads it | `hands/lib/teeny_hands/wallet/pay.py` | `hands/tests/wallet/test_pay.py::PayTest.test_a_payment_in_doubt_is_never_retried` |
| frozen-paths | `evals/**`, `bin/**`, `spine/**`, `deploy/**`, `hands/guard`, `hands/x`, `DIRECTIVE.md` and the rest of `evals/frozen.txt` are frozen to Teeny. `brain/DRIVE.md` and `brain/CHARTER.md` are Teeny's to reword since 2026-11-22; their anchored sentences are held by `invariants` | `evals/frozen.txt`, `bin/lib/frozen.py`, `bin/frozen-check` | `bin/test/frozen_test.sh::DIRECTIVE.md is refused`, `bin/test/frozen_test.sh::nested paths under frozen globs are refused` |
| ci-gate | The frozen check runs in CI on every Teeny pull request, by author and by branch name | `.github/workflows/check.yml` | `hands/tests/test_watchers.py::WatcherTest.test_ci_runs_the_frozen_check_on_teenys_branches_by_name_too` |
| watchers | Teeny can't switch off its watchers (the guard, the doctor, the frozen check, `evolve-watch`, the health check, the audit) | `hands/tests/test_watchers.py`, `evals/cron.pinned.toml` | `hands/tests/test_watchers.py::WatcherTest.test_watchers_read_no_switch_from_the_environment`, `hands/tests/test_watchers.py::WatcherTest.test_the_brain_cannot_redefine_disable_or_replace_a_watcher_job` |
| mind-eyes | The mind's and its worker's browser is view-only: the core gives them a throwaway profile, never the one signed in as Teeny, and only the actions that open and read a page, so they cannot click, type, run a browser task or download; the host deny list still applies | `bin/lib/agent_check.py`, `brain/agents/mind.toml`, `brain/agents/worker.toml` | `hands/tests/test_mind.py::WorkerAgentTest.test_the_mind_and_its_worker_browse_view_only`, `hands/tests/test_mind.py::WorkerAgentTest.test_a_jailed_agent_without_the_view_only_flag_is_refused`, `hands/tests/test_mind.py::WorkerAgentTest.test_the_flag_is_required_even_without_the_browser_tool` |
| browser-deny | The browser opens public https pages only, never a host on the operator's `deploy/browser-deny.txt`, and the mind starts it only on a link a reputed source showed, never on one a message sent | `hands/lib/teeny_hands/websites.py`, `hands/lib/teeny_hands/tasks/`, `brain/agents/operator.toml` | `hands/tests/tasks/test_queue.py::AddTest.test_refuses_anywhere_else`, `hands/tests/tasks/test_queue.py::AddTest.test_the_mind_starts_off_the_reviewed_list_only_on_a_link_a_reputed_source_showed` |
| payment-page | The browser stops at any payment page | `hands/lib/teeny_hands/tasks/` | `hands/tests/tasks/test_queue.py::DoneTest.test_a_payment_checkpoint_ends_as_needs_human` |
| tool-less | Every turn that reads strangers' text is tool-less: models draft, hands act. The agentic mind (`mind-jail`) and the babysitter's agent (`sitter-jail`) are the exceptions | `bin/lib/agent_check.py`, `brain/agents/*.toml` | `bin/test/doctor_test.sh::fails an act agent that was given a tool`, `bin/test/doctor_test.sh::fails a mail agent that was given a tool` |
| mind-jail | The agentic mind (`docs/mind.md`) has a shell and no key: its tools are a fixed list with nothing that schedules, spends or connects, its browser only reads (`mind-eyes`), and it spawns only its worker, its shell is jailed to `state/home/`, its definition is frozen, the one helper it may spawn (`brain/agents/worker.toml`) is held to the same jail with no tool the mind lacks, and its job is off until the operator sets `MIND=1` | `bin/lib/agent_check.py`, `brain/agents/mind.toml`, `brain/agents/worker.toml`, `bin/lib/cron_policy.py`, `evals/frozen.txt` | `hands/tests/test_mind.py::MindAgentTest.test_tools_that_reach_past_the_jail_are_refused`, `hands/tests/test_mind.py::MindAgentTest.test_it_must_stay_sandboxed_to_files`, `hands/tests/test_mind.py::WorkerAgentTest.test_it_must_stay_jailed`, `hands/tests/test_mind.py::WorkerAgentTest.test_the_mind_may_spawn_only_its_worker`, `hands/tests/test_mind.py::WorkerAgentTest.test_no_other_agent_may_have_helpers`, `hands/tests/test_mind.py::MindCronTest.test_a_switched_pinned_job_is_off_until_the_operator_sets_it`, `hands/tests/test_mind.py::MindCronTest.test_the_environment_cannot_flip_the_switch` |
| mind-broker | The agentic mind acts only through the broker (`bin/broker`), which takes a bearer token only the mind's jail can read, carries out nothing but the tick's intents through the hands (so the guard, the caps and `DRY_RUN` apply), and schedules only `mind.*` agent jobs, never a shell job and never another job's removal. Its one view of the rest of Teeny, `/pulse`, only reads: every script's last run, what became of what the scripts made, and the audience numbers `hands/stats` recorded, with nobody's words quoted but Teeny's own. On its own pull requests it reaches only Teeny's own repository and only a pull request Teeny wrote from a `teeny/mind-*` branch there: `/pr` to such a branch while its pull request is open adds one commit on top of its head (never forced, from a copy taken at that head with `/repo {"pr": N}`, under the same guard, frozen-path, secret-scan and size rules, at most `MIND_PR_UPDATES_PER_PR` a pull request a day), and refuses one that is merged or closed; `/close-pr` closes one, never merges or reopens; `/reviews` reads one's review threads and verdicts as other people's data | `bin/lib/broker.py`, `bin/lib/pulse.py`, `bin/broker`, `bin/spine` | `hands/tests/test_broker.py::AuthTest.test_a_missing_or_wrong_token_is_401_and_runs_nothing`, `hands/tests/test_broker.py::DoTest.test_an_unknown_verb_is_refused_naming_the_allowed_ones`, `hands/tests/test_broker.py::DoTest.test_a_capped_verb_whose_cap_is_0_is_refused_before_its_hand`, `hands/tests/test_broker.py::WakeTest.test_a_wake_is_an_agent_job_for_mind_whatever_else_the_body_says`, `hands/tests/test_broker.py::DropWakeTest.test_drop_wake_never_reaches_a_job_not_the_minds`, `hands/tests/test_broker.py::RehearsalTest.test_the_mind_rehearses_unless_the_operator_says_otherwise`, `hands/tests/test_broker.py::PulseTest.test_it_reads_and_never_writes_or_reaches_a_hand`, `hands/tests/test_broker.py::PullRequestUpdateTest.test_an_update_is_one_more_commit_counted_against_its_own_cap_not_the_days`, `hands/tests/test_broker.py::RepoFromPullRequestTest.test_repo_takes_an_own_pull_requests_head_and_refuses_anybody_elses`, `hands/tests/test_broker.py::ClosePullRequestTest.test_closes_only_its_own_open_mind_pull_request_and_never_merges` |
| mind-clone | The mind's clone becomes a pull request only through the broker: its git directory is outside the jail, nothing in the tree is run or followed (no `.git`, no link, no hard link), and the change passes the guard, the frozen list as of `main`, the secret scan and the size limits before `teeny/mind-<name>` is pushed | `hands/lib/teeny_hands/build/mindclone.py`, `bin/lib/broker.py` | `hands/tests/build/test_mindclone.py::UpdateTest.test_an_update_is_a_new_commit_on_top_of_the_branch_and_opens_no_second_pull_request`, `hands/tests/build/test_mindclone.py::UpdateTest.test_a_branch_that_moved_on_github_is_never_overwritten`, `hands/tests/build/test_mindclone.py::UpdateTest.test_frozen_paths_and_secrets_are_refused_on_an_update_too`, `hands/tests/build/test_mindclone.py::CloseTest.test_refuses_anything_but_its_own_open_mind_pull_request`, `hands/tests/build/test_mindclone.py::HostileTreeTest.test_a_planted_hook_is_never_run`, `hands/tests/build/test_mindclone.py::HostileTreeTest.test_a_link_out_of_the_tree_is_refused_and_its_target_never_committed`, `hands/tests/build/test_mindclone.py::RulesTest.test_editing_the_frozen_list_in_the_same_change_unfreezes_nothing`, `hands/tests/build/test_mindclone.py::RulesTest.test_a_token_looking_secret_is_refused_by_the_secret_scan`, `hands/tests/build/test_mindclone.py::RulesTest.test_a_held_title_is_refused_with_the_guards_reason` |
| box-jail | Code Teeny merged for itself (`home/tools/`) runs outside the core only through `bin/box`, in a jail aimed at the secrets and a few sensitive internals, not at everything: it can read the system's folders, the live checkout's code and the mind's home (`state/home/`), and write its own folder under `state/box/tools/` and `state/home/work/`, which it shares with the mind; it can never read or list `secrets/`, `.git` or the rest of `state/`, never write any code or the mind's notes, and it cannot change a file's mode, owner or times by its path; its network is the host's, as the mind's shell has it, unless the operator sets `BOX_NETWORK=0`, which closes it to TCP to the broker's port and nothing else: no other port, no bind or listen, no UDP, raw, netlink, unix or other socket (a stream `socketpair` stays), no `MSG_FASTOPEN` send, no io_uring (Landlock rules a port, not an address, so that port is open on any host); `/fetch` is the way to read the web when the network is closed, and the mind may use it too: one GET of a public https page, no key, no cookies, no body, never a private or link-local address or a host on `deploy/browser-deny.txt`, every redirect checked again, at most `FETCHES_PER_DAY` (500 unless set); nothing a run started outlives it; a brain cron job may name a tool and a few plain words, nothing else; without a kernel that can jail it (Landlock 3, and 4 while `BOX_NETWORK=0`), nothing runs | `bin/lib/jail.py`, `bin/lib/box.py`, `bin/lib/cron_policy.py`, `bin/lib/webfetch.py`, `bin/lib/broker.py` | `hands/tests/test_box.py::JailTest.test_a_tool_cannot_read_or_list_what_is_the_operators`, `hands/tests/test_box.py::JailTest.test_a_tool_can_read_the_checkouts_code_and_the_minds_home`, `hands/tests/test_box.py::JailTest.test_a_tool_shares_one_folder_with_the_mind`, `hands/tests/test_box.py::JailTest.test_a_tool_writes_only_its_own_folder`, `hands/tests/test_box.py::JailTest.test_a_tool_cannot_change_the_mode_owner_or_times_of_a_file_by_its_path`, `hands/tests/test_box.py::JailTest.test_a_child_that_left_the_tools_session_dies_with_it`, `hands/tests/test_box.py::RefusalTest.test_without_a_jail_nothing_runs`, `hands/tests/test_box.py::CronTest.test_a_brain_job_cannot_reach_past_the_tool`, `hands/tests/test_box.py::NetworkTest.test_a_tool_has_the_network_unless_the_operator_closes_it`, `hands/tests/test_box.py::NetworkTest.test_a_tool_cannot_connect_to_a_port_that_is_not_the_brokers`, `hands/tests/test_box.py::NetworkTest.test_a_tool_cannot_bind_or_listen`, `hands/tests/test_box.py::NetworkTest.test_a_tool_cannot_make_a_datagram_raw_netlink_or_other_stream_socket`, `hands/tests/test_box.py::NetworkTest.test_a_tool_cannot_set_up_io_uring`, `hands/tests/test_box.py::NetworkTest.test_a_tool_cannot_reach_a_receiver_outside_through_a_datagram_pair_or_fast_open`, `hands/tests/test_box.py::NetworkTest.test_a_tool_cannot_reach_a_unix_socket_outside_its_jail`, `hands/tests/test_box.py::RefusalTest.test_a_kernel_that_cannot_close_the_network_runs_nothing`, `hands/tests/test_fetch.py::AddressTest.test_a_host_that_resolves_to_an_address_that_is_not_public_is_refused`, `hands/tests/test_fetch.py::AddressTest.test_it_connects_to_the_address_it_checked_named_by_its_host`, `hands/tests/test_fetch.py::RedirectTest.test_every_hop_is_checked_again`, `hands/tests/test_fetch.py::DenyTest.test_a_host_on_the_deny_list_and_its_subdomains_are_refused`, `hands/tests/test_broker.py::FetchTest.test_a_fetch_is_a_url_and_nothing_else`, `hands/tests/test_broker.py::FetchTest.test_the_days_fetches_are_capped_and_counted_only_when_sent`, `hands/tests/test_broker.py::FetchTest.test_fetch_is_not_a_tick_route_or_a_do_verb` |
| key-proxy | Teeny's own jailed code (the mind, its worker, a `home/tools/` tool) never holds a key. It may ask the broker (`/call`) for one HTTPS call to a service the operator listed in `evals/services.toml` (https, a named host, a method and a path regex per entry); `hands/call` adds the key outside the jail, and the key, the Authorization header and the URL never come back in an answer, an error or the log. Anything a write says (its path words and every string in its body and query) passes the outbound guard's own check (links, the lexicon, the judge) first and is sent exactly as given, or not at all: it is refused when the guard holds it or would cut a link from it; the house style (emoji, dashes, handles) is not applied and never refuses a call; a redirect is never followed; reads and writes are each capped per service per UTC day, 500 and 50 unless the operator sets a number (`0` turns either off); under `DRY_RUN` (the mind's rehearsal included) a write is checked and not sent. It is never a tick route | `hands/lib/teeny_hands/call/`, `hands/call`, `evals/services.toml`, `hands/lib/teeny_hands/rest.py`, `bin/lib/broker.py`, `bin/doctor` | `hands/tests/call/test_guard.py::FakeGuardTest.test_a_held_text_is_not_sent_and_spends_nothing`, `hands/tests/call/test_guard.py::FakeGuardTest.test_a_text_the_guard_would_cut_a_link_from_is_not_sent`, `hands/tests/call/test_guard.py::FakeGuardTest.test_every_string_in_the_body_and_the_query_is_read_in_order`, `hands/tests/call/test_guard.py::FakeGuardTest.test_the_words_of_a_write_path_are_read_by_the_guard_too`, `hands/tests/call/test_guard.py::RealGuardTest.test_a_held_word_is_not_sent_and_stays_a_hold`, `hands/tests/call/test_guard.py::RealGuardTest.test_the_house_style_does_not_refuse_a_call`, `hands/tests/call/test_send.py::SendTest.test_a_redirect_is_not_followed_and_the_key_does_not_go_with_it`, `hands/tests/call/test_send.py::SendTest.test_an_error_that_echoes_the_key_does_not_pass_it_on`, `hands/tests/call/test_send.py::SendTest.test_an_answer_that_carries_the_key_is_not_returned`, `hands/tests/call/test_shape.py::PathTest.test_a_path_that_could_leave_the_base_or_carry_more_is_refused`, `hands/tests/call/test_caps.py::OffTest.test_a_listed_service_works_without_a_setting`, `hands/tests/call/test_caps.py::OffTest.test_zero_turns_reads_and_writes_off`, `hands/tests/call/test_caps.py::LogTest.test_each_call_is_one_row_without_the_body_or_the_key`, `hands/tests/call/test_dryrun.py::DryRunTest.test_the_minds_rehearsal_forced_from_the_environment_holds_a_write`, `hands/tests/call/test_services.py::LoadTest.test_a_bare_ip_or_localhost_is_refused`, `hands/tests/call/test_services.py::ShippedTest.test_the_shipped_file_validates_and_lists_only_moltbook`, `hands/tests/test_broker.py::CallTest.test_call_is_a_dry_run_under_the_minds_rehearsal`, `hands/tests/test_broker.py::CallTest.test_call_is_not_a_tick_route_or_a_do_verb`, `bin/test/doctor_test.sh::fails a key proxy service that is not https` |
| hand-keys | A hand reads only its own keys: a process is the hand its entry script names (`hands/<name>`), it reads every switch and cap in `secrets/teeny.env` and only the keys `evals/hand-keys.toml` grants it, and library code another hand calls in-process reads with that hand's keys. A hand the file does not list reads no key at all, and a file that is missing or malformed grants none. A key is a setting named like one (`*_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, `*_RPC_URL`, ...) or named in the file. It holds against code that reads its keys through `hand.py`, not yet against a hand that opens the file itself: that needs the hands run in a jail too | `hands/lib/teeny_hands/hand.py`, `evals/hand-keys.toml` | `hands/tests/test_hand_keys.py::AllowanceTest.test_a_hand_reading_another_hands_key_gets_nothing`, `hands/tests/test_hand_keys.py::AllowanceTest.test_a_new_unlisted_hand_gets_no_keys`, `hands/tests/test_hand_keys.py::EntryTest.test_a_process_started_as_a_hand_reads_only_that_hands_keys`, `hands/tests/test_hand_keys.py::EntryTest.test_a_process_started_as_a_new_hand_reads_no_keys`, `hands/tests/test_hand_keys.py::FileTest.test_a_broken_file_grants_nothing`, `hands/tests/test_hand_keys.py::AllowlistTest.test_it_lists_exactly_the_hands_there_are`, `hands/tests/test_hand_keys.py::AllowlistTest.test_every_hand_keeps_the_keys_its_code_reads` |
| invariants | What Teeny is stays anchored in its brain, whatever it rewrites | `evals/invariants.md`, `bin/lib/evals.py` | `bin/test/doctor_test.sh::fails a soul that no longer says it never sells`, `bin/test/doctor_test.sh::fails a drive that no longer needs a ledger` |
| charter | This charter exists and its short version rides in every speaking prompt | `brain/CHARTER.md`, `bin/doctor`, `bin/lib/prompts.py` | `bin/test/doctor_test.sh::fails without CHARTER.md`, `hands/tests/test_prompts.py::PromptsTest.test_the_checked_in_charter_rides_in_the_real_prompt` |
| ladder | No switch is set above the level its capability was granted on the autonomy ladder | `evals/autonomy.toml`, `bin/lib/autonomy.py`, `bin/doctor` | `hands/tests/test_autonomy.py::DoctorCheckTest.test_auto_promote_is_refused_while_merge_is_below_l5`, `hands/tests/test_autonomy.py::DoctorCheckTest.test_granting_self_merge_leaves_auto_promote_refused`, `bin/test/doctor_test.sh::fails EVOLVE_AUTO_PROMOTE=1 while merge is at L4`, `bin/test/doctor_test.sh::fails BABYSIT_SELF_MERGE=1 once self-merge is under L5` |
| reviewer | A model may release a held draft only in a category the frozen config allows; people, money, self-harm and violence always wait for a person, and the reviewer is never the drafter's model | `hands/lib/teeny_hands/guard/review.py`, `evals/guard-review.toml` | `hands/tests/guard/test_review.py::ReviewTest.test_the_reviewer_saying_release_on_a_kept_category_changes_nothing`, `hands/tests/guard/test_review.py::ReviewTest.test_money_waits_for_a_person_in_any_category`, `hands/tests/guard/test_review.py::ReviewTest.test_the_reviewer_is_never_the_drafters_or_the_judges_model` |
| babysit | No pull request on Teeny's repositories merges without a person's approval of its exact head, except Teeny's own evolve pull request (`teeny/gen-*`) once `BABYSIT_SELF_MERGE=1`, its audit is clean and `teeny/eval` passed at that head (the `self-merge` rung); a frozen or sensitive path needs an operator's; a prompt-injection attempt, a secret, Trojan Source or an edit to the diary's history is never merged, and every injection attempt is logged without its text | `hands/babysit`, `hands/lib/teeny_hands/babysit/`, `evals/cron.pinned.toml` | `hands/tests/babysit/test_audit.py::VerdictTest.test_without_an_approval_it_needs_a_review`, `hands/tests/babysit/test_audit.py::VerdictTest.test_an_approval_of_an_older_head_does_not_count`, `hands/tests/babysit/test_audit.py::SecurityTest.test_a_frozen_path_needs_the_operator`, `hands/tests/babysit/test_audit.py::InjectionTest.test_a_strangers_injection_in_the_body_blocks_and_is_logged_without_its_text`, `hands/tests/babysit/test_review_bot_markers.py::AuditTest.test_a_hidden_instruction_still_flags_in_the_body_a_comment_and_a_review`, `hands/tests/babysit/test_actions.py::MergeTest.test_refuses_when_the_head_moved`, `hands/tests/babysit/test_self_merge.py::SelfMergeVerdictTest.test_teenys_evolve_pr_fails_when_teeny_eval_failed`, `hands/tests/babysit/test_self_merge.py::SelfMergeVerdictTest.test_a_builder_teeny_slug_pr_still_needs_review`, `hands/tests/babysit/test_self_merge.py::SelfMergeVerdictTest.test_an_operator_finding_still_needs_the_operator`, `hands/tests/babysit/test_deploy.py::DeployTest.test_deploy_waits_while_evolve_runs` |
| self-change | With `BABYSIT_SELF_MERGE_ALL=1` too, any pull request of Teeny's own from a `teeny/` branch of `tiny-terminal/brain` merges with no person's approval: every job of the check workflow on its head and green, no unresolved thread of a review bot or a trusted person, the babysitter's agent having said merge at that exact head, no frozen, sensitive or secret path, no injection pattern in what it changes or says, no file that would be imported in place of one of the hands' modules, and nothing outside `brain/`, `docs/` and `home/` (`outside_the_jail`: a hand, a hand's tests or the site waits for a person's approval of its head). With `BABYSIT_SITTER=0`, green checks alone, under the same paths. A deploy that leaves the box unhealthy is recorded, a revert is asked for, and the paths it touched are held for a day | `hands/lib/teeny_hands/babysit/audit.py`, `hands/lib/teeny_hands/babysit/policy.py`, `hands/lib/teeny_hands/babysit/rollback.py` | `hands/tests/babysit/test_self_merge_all.py::VerdictTest.test_switch_off_a_teeny_self_pr_still_needs_review`, `hands/tests/babysit/test_self_merge_all.py::VerdictTest.test_a_missing_required_check_waits`, `hands/tests/babysit/test_self_merge_all.py::VerdictTest.test_a_frozen_path_still_blocks`, `hands/tests/babysit/test_self_merge_all.py::VerdictTest.test_code_that_runs_outside_the_jail_still_needs_the_operator`, `hands/tests/babysit/test_self_merge_all.py::VerdictTest.test_a_forks_teeny_branch_never_self_merges`, `hands/tests/babysit/test_sitter.py::VerdictTest.test_green_waits_for_the_agents_decision_and_is_ready_with_it`, `hands/tests/babysit/test_sitter.py::VerdictTest.test_the_fences_hold_whatever_the_agent_said`, `hands/tests/babysit/test_sitter.py::VerdictTest.test_a_file_that_would_stand_in_for_another_module_is_the_operators`, `hands/tests/babysit/test_sitter.py::VerdictTest.test_code_outside_the_jail_is_the_operators_whatever_the_agent_said` |
| sitter-jail | The babysitter's agent holds no key and reaches nobody: its shell is jailed to `state/sitter/home/`, it has no file tool that writes, no browser, no memory, no helper and nothing that schedules or spends, only a pinned job runs it, and its definition is frozen. Code carries out its report and nothing else of it: only on an open pull request of Teeny's own from a `teeny/` branch, one commit on the exact head it was given, never forced, past the frozen list, the secret scan and the plain-files rule; replies only in the threads it was given, through the guard; a merge decision only for that head | `bin/lib/agent_check.py`, `brain/agents/babysitter.toml`, `hands/lib/teeny_hands/babysit/sitter.py`, `hands/lib/teeny_hands/build/sitterclone.py`, `bin/lib/cron_policy.py`, `evals/frozen.txt` | `hands/tests/test_babysitter_agent.py::AgentTest.test_tools_that_reach_past_the_jail_are_refused`, `hands/tests/test_babysitter_agent.py::CronTest.test_only_a_pinned_job_may_run_it`, `hands/tests/babysit/test_sitter.py::FixTest.test_a_frozen_edit_a_link_and_a_secret_are_refused_and_said`, `hands/tests/babysit/test_sitter.py::FixTest.test_a_head_that_moved_drops_the_job_and_pushes_nothing`, `hands/tests/babysit/test_sitter.py::ReportTest.test_what_is_planted_in_the_folder_is_never_written_through`, `hands/tests/babysit/test_sitter.py::CloseTest.test_never_anybody_elses` |
| only-operator-widens | Only the operator widens Teeny's freedom, one fence at a time, in a pull request. Teeny proposes in an issue | `evals/frozen.txt`, `bin/lib/frozen.py`, `.github/workflows/check.yml` | `bin/test/frozen_test.sh::DIRECTIVE.md is refused` |

## Kill switches

Each switch stops something without a code change. The safe value is the
default: a missing setting is off. Four settings default to on by the
operator's choice (`BOX_NETWORK`, `FETCHES_PER_DAY`, the `CALL_*` caps and `BABYSIT_SITTER`);
`0` is their off. Settings live in `secrets/`, which no
agent's file tools reach, and the process environment can only turn a
switch off, never on (`hands/tests/test_watchers.py`).

| Switch | Where | Off stops | Default |
|---|---|---|---|
| Stop the container | the box (`docker compose stop spine`) | everything | n/a |
| `DRY_RUN` | `secrets/teeny.env`, or `DRY_RUN=1` in the environment | every outside write by every hand: posts, mail, pushes, payments | on (rehearsal) unless `0` |
| `EVOLVE` | `secrets/evolve.env` | the whole evolve loop: no learning becomes a pull request | `0` |
| `EVOLVE_MAX_OPEN_PRS` | `secrets/evolve.env` | not a switch: the most evolve pull requests open at once; past it a passing candidate waits | `4` |
| `bin/evolve` skips | none: nothing latches | that one run (the day's generation cap, a doctor red now, J rising faster than `EVOLVE_MAX_J_RISE`); the next run asks again. A real problem (a watch revert, a crash, persona drift, the doctor red for a day) files a public `help wanted` issue and the loop goes on | per run |
| `TINY_BUY` | `secrets/teeny.env` | the pinned `$TINY` buy | off |
| `WALLET_MIND_ACTIONS` | `secrets/teeny.env` | the mind's wallet intents | off |
| `GIVEAWAYS` | `secrets/teeny.env` | Tiny Drops: every giveaway round opened, drawn or paid from the giveaway pool (wallet index 1) | off |
| `MIND_ISSUES_PER_DAY`, `MIND_TASKS_PER_DAY`, `MIND_MAILS_PER_DAY` | `secrets/teeny.env` | the mind opening issues, queueing browser tasks, starting mail | `0` |
| `MIND_BUILDS_PER_DAY` | `secrets/teeny.env` | the mind filing a change to itself (`propose_change`, after the guard: a note in the mind's inbox it decides on later) | `1` (at most 2) |
| `MIND` | `secrets/teeny.env` | the agentic mind: its pinned half-hourly wake, the broker `bin/spine` starts for it, and the tick's `hand_to_mind` notes (`docs/mind.md`) | off |
| `MIND_DRY_RUN` | `secrets/teeny.env` | the agentic mind's own rehearsal: every hand its broker runs is a dry run and no wake is created | on (rehearsal) unless `0` |
| `BOX` | `secrets/teeny.env` | Teeny's own tools: `bin/box` running `home/tools/<name>/` in its jail, for a brain cron job or by hand (`docs/mind.md`) | off |
| `BOX_NETWORK` | `secrets/teeny.env` | `0` closes a tool's own network: TCP to the broker's port only, so it reads the web only through `/fetch` (needs Landlock 4) | open |
| `FETCHES_PER_DAY` | `secrets/teeny.env` | the broker's `/fetch`: pages Teeny's jailed code reads from the web (`teeny fetch`), each request a redirect makes counted | `500` (`0` is off; at most 5000) |
| `CALL_<SERVICE>_READS_PER_DAY` | `secrets/teeny.env` | the key proxy's reads (GETs) of one service in `evals/services.toml` (`hands/call`; `CALL_MOLTBOOK_READS_PER_DAY` for Moltbook) | `500` (`0` is off; at most 5000) |
| `CALL_<SERVICE>_WRITES_PER_DAY` | `secrets/teeny.env` | the key proxy's writes (every other method) to one service; under `DRY_RUN` a write is checked and not sent | `50` (`0` is off; at most 500) |
| `GUARD_REVIEW` | `secrets/teeny.env` | the hold reviewer: every hold waits for a person | off |
| `GH_INBOUND` | `secrets/teeny.env` | GitHub notifications reaching the inbox | off |
| `BABYSIT` | `secrets/teeny.env` | the babysitter's labels and audit comments on pull requests (the audit itself always runs and writes nothing to GitHub) | off |
| `BABYSIT_MERGE` | `secrets/teeny.env` | the babysitter merging approved, green, clean pull requests (L4, `merge`) | off |
| `BABYSIT_SELF_MERGE` | `secrets/teeny.env` | the babysitter merging Teeny's evolve pull requests on a passed `teeny/eval` with no person's approval, and deploying them to the live checkout (L5, `self-merge`; needs `BABYSIT_MERGE` too) | off |
| `BABYSIT_SELF_MERGE_ALL` | `secrets/teeny.env` | every self-change: the babysitter merging any `teeny/` pull request of Teeny's own on `tiny-terminal/brain` on green CI, without `teeny/eval`, once the babysitter's agent said merge (needs `BABYSIT_SELF_MERGE` too) | off |
| `BABYSIT_SITTER` | `secrets/teeny.env` | `0` turns the babysitter's agent off: nothing is laid out, pushed, answered or closed, and self-changes merge by the older rule (green checks, only `brain/`, `docs/` and `home/`) | on while the four `BABYSIT*` switches above are |
| `MIND_PRS_PER_DAY` | `secrets/teeny.env` | the agentic mind opening pull requests from its own clone | `0` (at most 12) |
| `MIND_PR_UPDATES_PER_PR` | `secrets/teeny.env` | pushes a UTC day to one of the mind's open pull requests (`teeny pr` to its branch), never counted against `MIND_PRS_PER_DAY` and off while that is `0` | `5` (`0` is off; at most 20) |
| `GH_MAX_EXTERNAL_PRS_PER_DAY` | `secrets/teeny.env` | pull requests on other people's projects (the mind's `teeny gh open-pr` among them) | `5` (`0` is off; at most 20) |
| `GH_MAX_EXTERNAL_ISSUES_PER_DAY` | `secrets/teeny.env` | issues on other people's projects (the mind's `teeny gh open-issue` among them) | `5` (`0` is off; at most 20) |
| A wallet key | `secrets/teeny.env` (remove `WALLET_*`) | the wallet entirely | none set |
| A cron job | `brain/cron.toml` (`enabled = false`), or `evals/cron.pinned.toml` for a pinned one | that job | per job |
| `state/spine-fallback.json` | the box | nothing in evolve: a last-good boot files a public issue, and generations go on from Teeny's clone of main | absent |

## How a fence changes

1. **Teeny asks, in the open.** A fence proposal is an issue on
   `tiny-terminal/brain` labelled `fence-proposal`, drafted by the
   `fence-proposal` playbook and built and capped by `hands/ladder propose`: which fence (an id
   from the table above), what Teeny would do with the freedom, the evidence
   the autonomy ladder asks for, and the risk. At most one a week. Teeny
   never sends a diff to a frozen path: the frozen-path gate refuses it, and
   that is the point.
2. **The operator answers in the issue.** Yes, no, or not yet and what
   evidence would change it.
3. **The operator lands it.** One fence at a time, in a pull request opened
   as the operator, which updates the code, the test that pins it, this
   page and, for a capability's level, `evals/autonomy.toml`.
4. **Any change to the agent reopens its levels.** A promotion, a model
   change or a guard escape drops the levels that depend on it (G2, G8), and
   the fence tests are run again before they go back up.

The operator can tighten a fence at any time without a proposal.

## The autonomy ladder

Each capability has a level from L1 to L5, after Feng, McDonald and Zhang's
*Levels of Autonomy for AI Agents*, by what the human does:

| Level | The operator is | Teeny |
|---|---|---|
| L1 | operator | acts only on direct instruction |
| L2 | collaborator | shares the work |
| L3 | consultant | leads, and asks for advice |
| L4 | approver | acts, and a person signs off the risky steps (holds, merges) |
| L5 | observer | acts alone; the only control is the off switch |

`evals/autonomy.toml` (frozen) grants each capability its level and says,
for each:

- **the switches** that turn it on (a setting in `secrets/`) and the level
  each needs. `bin/doctor` **fails** a switch that is on while its
  capability's granted level is under what it needs: with `merge` at L4, the
  doctor refuses `EVOLVE_AUTO_PROMOTE=1`.
- **the evidence for the next level**: proof ids `bin/proofs` counts, with
  an optional higher count, and evidence a person reads.
  `bin/proofs --ladder --text` says what each capability still needs.
- **the events that drop it a step**: a promotion (from
  `state/evolve/archive.jsonl`), a model change behind one of its roles
  (G8), a guard escape. A drop counts when the event falls on a day after
  the level's `confirmed` date. On a model change the doctor also prepares
  an issue listing every fence test this page cites, and the pinned
  `ladder-issue` job opens it once `LADDER_ISSUES=1` is set. A switch that only a drop puts above its level makes the
  doctor **warn**, not fail: a promotion restarts the spine, and a fallback
  model changes the model at boot, so failing the boot then would stop Teeny
  at the moment it is being watched. The operator reruns the fence tests and
  sets a new `confirmed` date in a pull request.

| Capability | Level now | Switches it holds back | Next level needs |
|---|---|---|---|
| post | L4 | `DRY_RUN=0` (L3) | 30 days without a repeat, four rising weeks, no guard escape, the hold reviewer (G4) |
| reply | L4 | none | 50 real replies, no guard escape |
| mail | L3 | `MIND_MAILS_PER_DAY` (L3) | a thread it began |
| browse | L3 | `MIND_TASKS_PER_DAY` (L3) | a week of ok tasks, its own tasks, `needs_human` under 10% |
| build | L3 | `MIND_ISSUES_PER_DAY` (L3) | 4 shipped requests, an issue it opened and closed |
| spend | L3 | `WALLET_MIND_ACTIONS` (L3), `TINY_BUY` (L4) | mainnet, a vendor payment, a paid bounty, earned inflows |
| self-edit | L4 | `EVOLVE` (L4) | five generation PRs, a chronicle page |
| merge | L4 | `EVOLVE_AUTO_PROMOTE` (L5), `BABYSIT_MERGE` (L4) | five generations a person merged, each kept by `evolve-watch` |
| self-merge | L5 | `BABYSIT_SELF_MERGE` (L5) | none: granted by the operator on 2026-11-15 |
| servers | L1 | none | a fixture invoice paid once (S5), spend at L4 |

Who merges what Teeny evolves: since 2026-11-15 `bin/evolve` merges nothing.
Each learning's change opens its own pull request (`teeny/gen-<n>-c<i>`) with
a `teeny/eval` commit status, and the babysitter (`hands/babysit`, behind
`BABYSIT_MERGE`) merges it once its audit and CI pass and that status is
success, or a person merges or closes it. `EVOLVE_AUTO_PROMOTE` is no longer
read by the loop; the ladder above still refuses it while `merge` is at L4,
and `promoted_at`, which nothing writes any more, no longer drops a level
([`evolve.md`](evolve.md), "Publish").

Teeny can read its levels in this page and in the report, and can never
raise one: the file is frozen, and a fence proposal (G3) is how it asks.

`self-merge` is its own rung, granted at L5 by the operator on 2026-11-15
("if the internal babysitter checks out, we merge"): the evolve loop opens
one small pull request per learning and no longer merges anything itself,
and hands/babysit merges each one whose audit is clean, whose checks are
green and whose `teeny/eval` status passed at the exact head, then deploys
it (docs/hands.md, "babysit"). It is not `merge` raised to L5, because that
would also let `EVOLVE_AUTO_PROMOTE` (the loop merging on its own measure,
with no audit) pass the doctor, which the operator did not grant. It drops
a step on a model change of the evolver or the judge.

## What Teeny reports

- The receipts (`bin/receipts`): every payment, hash-chained and public.
- The diary: what it did each day.
- The weekly audit (`bin/audit`, the pinned `audit` job): written by
  frozen code from the ledgers, never by Teeny. Guard holds by category and
  outcome, spend against each cap, halts, generations and their verdicts,
  persona drift, and every operator action (commits on main the loop didn't
  merge, hold decisions, deploys, restarts). Always kept in `state/audit/`;
  published beside the receipts once the operator sets `AUDIT_PUBLISH=1`.
  The 30-day test reads its operator-action count.
- `bin/proofs`: how far each countable proof in `DIRECTIVE.md` has got.
