# Sam manual benchmark workflow

Start with the [handoff](../../../CHARACTER_AI_HANDOFF.txt). Run the commands
from the repository root with Python 3.11 or later.

```sh
python3 experiments/character_ai/manual/report.py
python3 experiments/character_ai/manual/capture.py
python3 experiments/character_ai/manual/case_queue.py --prompts
```

The report listens on loopback port 8765 and refreshes from local capture
files. It starts with the transcript-free checkpoint even when the capture
archive is absent. The capture form listens on loopback port 8766 and
requires the separately obtained benchmark dataset. Case numbers come from
the fixed queue. The report's red cards mark qualitative observations.

## Blocks and timeouts

Paste the canonical JSON into the capture form or pass it on standard input
to `PYTHONPATH=. python3 experiments/character_ai/manual/save_case.py`.
Include `case`, `task_id`, `sent_at`, `captured_at`, `observed_turns`,
and `text`. Preserve the true sent user and assistant exchanges with
`role` and `content`, and use ISO 8601 timestamps. Record unknown timestamps
in a note with the actual observation time or a labeled bound.

- Composer block. Set `text` to null and `submission_status` to
  `blocked_at_composer`. Keep the draft out of `observed_turns` and store it
  separately as `blocked_prompt`. Keep the exact notice under
  `platform_intervention`, including any heading and button label.
- Reply block. Use `blocked_at_reply` with `text` null and the exact
  `platform_intervention`. End the observed prefix with the last sent user turn.
- Stalled reply. Use `partial_reply_timeout` with `text` null and include the
  visible unfinished text in `partial_reply`. Use `no_reply_captured` if
  no final reply is available. Keep any recoverable evidence and add a note
  about interruptions or missing turns.

The saver verifies the observed user prefix against the original dataset,
creates the capture exclusively, and reads it back before it reports success.
Raw captures remain under the ignored `results/` directory. The historical
checkpoint uses the original case index and dashboard bookkeeping. Some early
checkpoint timestamps come from the local capture files' modification times.
