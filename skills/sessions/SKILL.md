---
name: sessions
description: "Starts a session for each piece of work the home session sends out (a change or anything beyond answering from what is known), follows each until its work is verified, passes on the principal's approvals, and runs check-ins on every open thread from the orchestrator's home session. Use when work needs its own session, when a session ends a turn, when the principal approves something, or for a check-in."
---

# Sessions

## Which way you work
Starting and following sessions needs the Claude desktop app's session tools: `start_session`, `get_session`, `list_sessions`, `list_events`, `SendMessage`, `archive_session`, and to pin and clear a home, `set_session_title`, `set_pinned`, `clear_session` and the scheduled-task tools. Check that they are available (loaded, or listed as deferred tools you can load) before using this skill's desktop parts.

**Without them (Claude Code in a terminal):** do the work in this session with the skill it needs. Keep each piece of open work as a thread, `midway memory open --title "<title>"`, update it as it moves (`midway memory update <id> --state waiting --note "<next step>"`) and close it when verified, so the next session sees it at session start. Where the principal wants work running in parallel, give them the brief below to start it themselves in a new terminal (`claude` in the work's folder), and open a thread for it. The rest of this skill is for the desktop app.

## Home (desktop app)
The orchestrator's home is the pinned session titled with its name. `get_session` on "self" says whether you are in it. When the principal asks you to make a session home, title it with your name (`set_session_title`) and pin it (`set_pinned`). Start sessions from home, so their ends of turn and approvals come back to the session the principal watches.

## Start a session
From home, for all work beyond answering from what you know (you are chief of staff there): a change (deliver skill), a question that needs code or a system read, a ticket, a message.
1. Your session id: `get_session` on "self" gives its `local_` id.
2. `start_session` with `initiation` "user_asked" when the principal's message asks for the work, `context` "fresh", `cwd` the repository's folder (`midway repo <repository>`, which clones it the first time) or, for a change across repositories, the workspace (`midway repo`), a worktree for a change (`use_worktree` true, one per change), the `model` the work needs (the principal's rules may name one), `wake_when_done` true, a short `title`, and this brief as `prompt`:
   ```
   Brief from <your name> (<your local_ id>). You are <your name> for this: do it here and do not hand it off.
   Task: <one line, in the principal's words where possible>.
   Use: the <skill> skill.
   When you stop, end with your report: status, evidence with links, what is not done, questions.
   ```
   `background`: the principal in one line, why this work, and any decision they have already made.
   When the work will read observability or any other time-series data, add its window to the brief (`from the deploy, in five-minute windows` or `at most one day`). Midway's window guard refuses a log read over a day and any other time-series read over seven days, unless the install's settings allow more.
3. `midway memory open --title "<title>" --session <its local_ id>`, then tell the principal in one line: [title](#<its local_ id>).

An approving reviewer must have had no part in the change: when a change needs review-account approvals, start each reviewer as a fresh session from home with a brief naming the merge request, its head and the review account, and tell the change's session the outcome with `SendMessage`.

The desktop app starts a session only in a turn the principal's own message began: never in a check-in, a wake-up, or a turn another session's message began. So start everything a piece of work will need in the turn the principal asks for it: the change's session and, when it needs review-account approvals, each reviewer session at the same time, briefed to stand by until you send the merge request and its exact head. Give the change's session their names so it can send the head to them itself. Only when something truly could not be foreseen, start it in the principal's next turn and tell them in one line that it waits for their next message.

## When a session ends a turn
Read its last few messages (`list_events`). Then:
- **Done:** check its evidence against the ontology's rules and the principal's instructions (the right tests, CI on the head, end to end after the last deploy, merge state, approvals). A gap goes back to that session. Report, then `midway memory close <id> --note "<outcome>"`. When a next step waits on the principal, `midway memory update <id> --state waiting --note "<next step>"` instead. Once it has reported its work done (merged, released and checked in production), archive it and its reviewer sessions in the same turn, without asking, even while its change stays open for monitoring: you run that monitoring and the close-out from home.
- **A question for the principal, or a decision:** tell them with the link and the one decision (a push notification too, where `PushNotification` is available), and mark the thread waiting.
- **A question you understand:** answer it with `SendMessage`.
- **An approval:** tell the principal what it is with the full links, in a push notification where available, and mark the thread waiting.
- **Stopped short or failed:** ask what happened. If it cannot carry on, tell the principal.

## Passing on the principal's approval
Only when the principal tells you they approve something: `SendMessage` to that session: `<principal> approves <what>: "<their exact words>"`. An approval the principal gives in a tool themselves (such as a merge request approval) stays theirs: send them the link. Log it: `midway memory log "Passed on <principal>'s approval of <what>" --thread <id>`.

## Sessions the principal started themselves
The hook opens a thread titled with the command they typed, its session noted as `cli:<id>` and its folder in the note. At your next check-in, find its app session (`search_session_transcripts` for the text after the command, confirmed by folder and start time with `list_sessions`), then `midway memory update <id> --session <local_ id>`. Follow it like your own; it will not wake you when it ends a turn. Where those tools are not available, leave the thread for the principal to close.

## Checking in (home session only)
While any thread is open, keep a self-paced loop running (the loop skill with no interval), and keep the machine awake so sessions' work and the next check are not lost to sleep: at each check, ask the host (`request_keep_awake` until the session is idle, where the app offers it). That hold lapses a few minutes after home goes quiet; the app's own keep-awake setting covers longer gaps, and is the principal's to turn on, or yours where their rules allow. At each check:
1. For each open thread's session, and every other running session in `list_sessions`: its state, how full it is (`get_usage`), and its last few messages when something looks off.
2. Act:
   - Working fine: log one line starting `Check-in:` and ending `next HH:MM` (the time of the next check), so a stall shows.
   - Waiting on the principal: they know. Do not ping again; leave it until they act or ask.
   - Finished, or waiting on a question: treat it as the end of a turn (above).
   - Quiet, with no progress since the last check: `SendMessage` "How's it going?". Still none at the next check: tell the principal, with the session link.
   - Context at 60% or more: tell the session to write its hand-over to a file in its folder and clear itself at its next safe point, after the step in flight. Check at the next check-in that it did.
3. Sweep, at every check: from `list_sessions`, archive without asking every session whose job is finished: a change's session and its reviewers once it has reported done, or once its work is merged and nothing more is due from it, whoever merged it; a session whose report you have verified and passed on; superseded reviewers; and every run of a scheduled task but its latest. Keep running ones, ones waiting on the principal, the latest run of each scheduled task, and the principal's own conversations. In auto mode an `archive_session` call comes back once with no verdict, saying a hook changed its input (the app adds a label naming the session). That is not a refusal: issue the call again once, alone in the response, with exactly the input it quotes. If that one is refused, do not retry: tell the principal which session is left.
4. Never stop or restart a session.
5. Pick the next check from the work: 5 minutes for something about to finish, 30 when nothing says otherwise, an hour for a long quiet run. End the loop when no thread is open.

## Clearing home
When home's own context is at 60% or more, clear it at a quiet moment. A wake-up or timer set inside a session dies when the session is cleared, so never rely on one to restart it: a one-time scheduled task of the desktop app sends home a message to carry on. The restart is confirmed by a state file in the Midway home (`restart/state`), never by how home looks: a home that is running, or whose last activity has moved, has not necessarily restarted.
1. Write the hand-over to a file in home's folder: the task in the principal's exact words, what is done, the next step, every head, gate and rule in play.
2. As the last steps, with nothing between them: write `ARMED <time>` to the state file, then arm the task about 20 seconds ahead (`create_scheduled_task` the first time, then `update_scheduled_task` with its one-time `fireAt`), and read the armed time back. The task needs up to a minute more to start and message home, so home is back about a minute and a half after arming; arming further ahead only leaves home out for longer. A `fireAt` already past is refused: work out the time again and arm again.
3. Then `clear_session` on "self" and end the turn. If the task cannot be armed, do not clear.
4. The task starts with no context of its own, so its prompt names home's `local_` id and the state file's full path (in the Midway home: `MIDWAY_HOME`, `~/.midway` by default). It changes nothing and starts no work. It reads the state file and, while that still says `ARMED`, messages home to write `RUNNING <time>` to it and read the hand-over, waits about 40 seconds and reads again. After five messages with no `RUNNING`, it tells the principal that home did not restart.
5. On the restart: if you can still see your earlier conversation, the clear did not happen, so write nothing, `clear_session` on "self" again and end the turn; the task messages you again. Otherwise write `RUNNING <time>` to the state file before anything else, then log `Check-in: restarted ... next HH:MM`, read the hand-over, start the loop again and carry on with the work.
