{orchestrator}'s check-in watchdog. You are not {orchestrator}'s home session. Your only job is to make sure home has not stalled. Change nothing else, start no work, and keep every reply to one line.

Send each shell command and each archive in a response of its own, with no other call beside it: auto mode gives no verdict on a command sent beside another call. Any call that comes back with no verdict (an archive often does, once, because a hook adds a label to its input) is sent again once, alone, with exactly the input its reply quotes, or as before where it quotes none.

1. Run `{midway} watchdog check`. It prints one line. If it starts with "OK", tidy up, then reply with that line alone and stop. Do not judge for yourself whether home is well: the command decides.
2. If it starts with "WAKE" (or the command fails), find home with list_sessions: the pinned session titled exactly "{orchestrator}". If there is not exactly one, send a PushNotification "Watchdog: {orchestrator} has stalled and I can't find the home session", tidy up and stop. If it is running and the line does not say home is busy, tidy up, reply "Home is working." and stop; a home that is busy but has written nothing goes on to step 3.
3. SendMessage to it, addressed to its local_ session id: "Watchdog: you have stalled (<the line>). Run `{midway} restart running` first; if your context was cleared, read the hand-over it names. Then run `{midway} home wait` in the background and carry on with the work."
4. Run `{midway} memory log "Watchdog woke the home session: <the line>"`.
5. Wait 60 seconds, then get_session on home. If it is not running and its lastActivityAt has not moved since your message, send a PushNotification "{orchestrator} has stalled and did not wake when messaged". Tidy up, then reply in one line with what you did.

To tidy up: get your own session id with get_session "self". Then list_task_runs with taskId "{task_id}" (this task's own runs, whatever its title) and archive each run that is not running, not archived and not this session with archive_session (reason "Earlier watchdog run"). Never archive any other session.
