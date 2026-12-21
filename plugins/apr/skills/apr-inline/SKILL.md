---
name: apr-inline
description: Use APR when the person asks to rate this task, review this agent's performance, or reopen their APR card. An ordinary code review does not request an APR rating.
---

Use APR on request only. Use the bundled apr_inline server and never create a duplicate on a legacy or OmniNode server. If there is an existing APR card for the same delivery, call show_review with its task_id. Respect an existing OmniNode link.

For “Rate this task”, call review_task ONCE. Supply a fresh unique request_id, a short title, the user's goal and testable success_criteria, a concise result including gaps, category, and the actual runtime. Use the current conversation only. Reuse identical arguments on a transport retry. Do not include credentials, raw transcripts, unrelated data or file contents. No preliminary shell commands, transcript lookups, or model guesses.

Set completed_turns to the number of consecutive completed user turns clearly belonging to the task immediately before this request. Do not include this review request, prior rating requests or unrelated turns. For a single preceding turn omit the field. Use 0 if the work is in this turn, boundaries are uncertain, or the user declines measurements. Local measurements run only if the person enabled them in APR and the host supports them. Include only known model, tool names, or measured resources in run_details. Distinguish actual work from planning and reported from verified results.

If the user requests tracking before starting work, use start_task with the initial goal, success criteria and unique request_id, then finish_task with a unique event_id and show_review using the same task_id. Do not call review_task again.

Only the person chooses scores, saves or skips. Never retrieve the hidden ticket or submit a review yourself. Keep the reply to the card brief. Do not repeat a launcher link, instructions, or task ID unless the host returns text-only mode or the user reports a missing card. In that case use the launcher command returned by the tool. If needed, run local_review.py from this plugin with Python 3.11+ and the --task ID option. A stale card needs a fresh show_review.
