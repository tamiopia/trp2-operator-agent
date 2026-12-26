# A crash and restart, traced (Dec 26, agent 0.8.1)

Made with the same driver as `tests/test_crash.py`, in the build environment, on the test stand-in
brain (no live model):

```
CRASH=after_send python tests/crash_driver.py <dir> start   # exit 17: killed right after the first mail left
python tests/crash_driver.py <dir> start                    # restart, same data folder
```

| File | What it shows |
|---|---|
| `steps.jsonl` | two processes (pid 15968, then 15973). The first does research, finds the owner's rule, drafts the mail to ana and is killed after the send, before its `execute`/`record` lines. The second takes the same event again (`prospect.new:ana`), does **not** build context or call the model again (it continues from the checkpoint), and its `execute` returns `msg-1`, the message already sent. Then it handles ben normally (`msg-2`). |
| `outbox.json` | the outbox after the restart: one row per outward action, keyed (`prospect:ana:0:send`), written before the action and looked up on a retry. One row for ana, one for ben. |
| `sandbox.json` | what the fake world received: ana once, ben once. |

So the send that was in flight when the process died was found by its key and not sent again.
The names (ana, ben, sara) are made-up test people.
