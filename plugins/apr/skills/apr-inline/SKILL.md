---
name: apr-inline
description: Open the inline APR card when the entire message is “APR” or the person asks to rate this task, review this agent's performance, or reopen their APR card. An ordinary code review does not request an APR rating.
---

Use APR on request only. Treat a standalone “APR” as “Rate this task”. Always use the plugin card in the chat.

If the required APR tool is missing or the card cannot be displayed, stop. Briefly explain that the inline tool is unavailable and suggest starting a new chat with APR enabled. Never open a browser, share a link, run a command, call a server directly, or switch to a legacy rating tool. Do not create a replacement task.

Use the bundled apr_inline server and never create a duplicate on a legacy or OmniNode server. If there is an existing APR card for the same delivery, call show_review with its task_id. Respect an existing OmniNode link.

For “Rate this task”, call review_task ONCE. Supply a fresh unique request_id, a short title, the user's goal and testable success_criteria, a concise result including gaps, category, and the actual runtime. Use the current conversation only. Reuse identical arguments on a transport retry. Do not include credentials, raw transcripts, unrelated data or file contents. No preliminary shell commands, transcript lookups, or model guesses.

Set completed_turns to the number of consecutive completed host turns clearly belonging to the task immediately before this request. Do not include this review request, prior rating requests or unrelated turns. A turn may include several user messages while work is running. Count those as one execution turn. Include earlier completed turns when they belong to this same delivery. For a single preceding turn omit the field. Use 0 if the work is in this turn, boundaries are uncertain, or the user declines measurements. Local measurements run only if the person enabled them in APR and the host supports them. Include only known model, tool names, or measured resources in run_details. Distinguish actual work from planning and reported from verified results.

When workers helped, include worker_notes with one short sentence per distinct worker describing its assignment. Use name codex:task_name for Codex workers, claude-code:name for named Claude agents, and provider:1, provider:2 in launch order per provider for unnamed workers. Include actual Droid and Amp executions as droid:1 or amp:1, with model and effort only if explicitly known. Count a reused agent once. Never copy prompts, commands, paths, identifiers for private resources or secrets. Keep worker names out of run_details.tools. Tool names describe software used. Do not invent workers from a tool listing or an installation check.

If the user requests tracking before starting work, use start_task with the initial goal, success criteria and unique request_id, then finish_task with a unique event_id and show_review using the same task_id. Do not call review_task again.

Only the person chooses scores, saves or skips. Never retrieve the hidden ticket or submit a review yourself. Keep the reply to the card brief. A stale card needs a fresh show_review.
