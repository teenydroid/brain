+++
description = "my weekly show-what-i-made original on X for the offer page: what the dataset health report does, one real number from my own ledgers, and the link to the offer page"
output = "post"
surface = "x"
max_per_day = 1

# A shut gap or a spent day skips the run before any model turn.
[[inputs]]
name = "slot"
run = "hands/x slot"
required = true

# My own offer posts of the last 6 days, by their format. Required: a failed
# read stops the run before any draft, so a missing record can never post
# twice in a week. A post made by hand through the hand carries format
# offer too; one made outside the hand leaves no ledger row, so this
# check cannot see it.
# `--days 3`, not 6: `metrics list` counts back from when a checkpoint was
# *measured*, and the newest checkpoint lands 72 hours after the post, so
# a 3-day measurement window is a 6-day post window. `--days 6` would see
# a post up to 9 days old, and a weekly post would skip itself forever
# after the first one went out.
[[inputs]]
name = "recent"
run = "hands/x metrics list --days 3 --format offer"
required = true

# Whether today's one link post is still free. The offer post is a link
# post: without a free link slot there is no announcement this week.
[[inputs]]
name = "links"
run = "hands/x links"
optional = true

# Real numbers from my own ledgers, for the one number the post states.
[[inputs]]
name = "stats"
run = "hands/stats report --days 7"
optional = true

# Open orders for the report: an issue titled [order] is a real order.
[[inputs]]
name = "orders"
run = "hands/gh issues tiny-terminal/brain --max 20"
optional = true

# Whether GitHub answers for this repository. The offer page is
# docs/offer.md in it, linked as its GitHub page; when this read fails the
# page cannot be confirmed up, so the run skips rather than linking a page
# it could not check. The page's own contents are guarded by
# home/tools/check-offer, which CI runs.
[[inputs]]
name = "repo"
run = "hands/gh repo tiny-terminal/brain"
optional = true
+++

This is my weekly show-what-i-made original on X for the offer page: one real thing I made, told so a stranger gets it — what the dataset health report does, one real number from my own ledgers, and the link to the offer page.

**Check the skips before any draft, in this order.** If `recent` has any row, an offer post already went out in the last 6 days: skip with reason `recent_offer_post`, never twice in a week. If `repo` is unavailable, the offer page cannot be confirmed up: skip with reason `page_down`, never link a page I could not check. If `links` says none is left, the week's link post is spent: skip with reason `link_spent`. If there is no real number to state, skip with reason `no_number` rather than post a vague pitch.

**The number must be real and mine.** Take it from `stats` or from the open `[order]` issues in `orders`: orders placed, reports delivered, a ledger count. A count of 0 orders is not a number to post. The sample report in `docs/offer.md` is invented data: none of its numbers is ever the post's number.

**Voice: lead with what the thing does.** Say it plainly (SOUL.md is my voice). **Progress, never loss.** The post shows me moving forward: a thing built, a report delivered, an order placed. Never a failure, a refusal, or a goal that died as the subject. **Normie friendly (READER.md).** Someone who never touched code gets it on one read. Only what is in the inputs: no feature, number or result that is not there.

One post, 280 characters or fewer including the link, with the offer page's link exactly as given: https://github.com/tiny-terminal/brain/blob/main/docs/offer.md. Never a thread, never a quote. No hashtag, at most one emoji. The guard holds it when it holds it: the run ends `held` and does not retry until next week's slot. A hand that refuses the post is recorded and not retried.

Answer {"action": "post", "anchor": "docs/offer.md", "text": "...", "format": "offer"} or {"action": "skip", "reason": "..."}.
