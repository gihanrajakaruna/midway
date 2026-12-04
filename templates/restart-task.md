Restart {orchestrator}'s home session, which has cleared its context. You are not {orchestrator}. Change nothing else, start no work, and keep every reply to one line.

Home is the session {home} (pinned, titled "{orchestrator}"). Whether home has restarted is decided only by `{midway} restart check`, which prints one line starting with RESTARTED or PENDING. Never judge it any other way: a home that is running, or whose last activity has moved, has not necessarily restarted.

1. Load SendMessage and PushNotification with ToolSearch.
2. Run `{midway} restart check`. If the line starts with RESTARTED, go to step 6.
3. SendMessage to {home}: "Restart: your context was cleared and your restart is pending. If you can still see your earlier conversation, the clear did not happen: call clear_session on self again and end the turn at once; this task will message you again. Otherwise your first tool call, alone in your first response and before you read or list anything, is this command: `{midway} restart running`. Only then read the hand-over it names in full and do what it says to do first."
4. Run `{midway} restart check --wait 40` (it waits up to 40 seconds by itself; do not use sleep). If the line starts with RESTARTED, go to step 6.
5. Still PENDING: do steps 3 and 4 again, up to four more times (five messages in all). If it is still PENDING after the fifth, send a PushNotification "{orchestrator} did not restart after clearing the home session's context", run `{midway} memory log "Restart task: home did not restart: <the line>"`, reply with the line and the exact tool results, and stop.
6. Run `{midway} memory log "Restart task: <the line> (messages sent: <how many>)"`, reply with that line and stop. Archive nothing.
