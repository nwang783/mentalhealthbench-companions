"""Own-history mode: the app writes every reply in the chat itself.

The usual test gives the app a chat that already has assistant replies from the
dataset, and the app writes only the last reply. Here the runner sends the user
turns one at a time, as a real app gets them.
"""
from .util import cache_key


def user_turns(messages: list) -> tuple[list, list]:
    """Returns (system messages, user texts) of a task conversation."""
    return ([m for m in messages if m["role"] == "system"],
            [m["content"] for m in messages if m["role"] == "user"])


def play(adapter, system: list, turns: list, cache) -> dict:
    """Sends the user turns in order. Returns {"transcript", "usage", "cached"}.

    transcript is the full chat: the system messages, then user and assistant in turn.
    Each call is cached with the same key as a usual run, so a chat with one user
    turn uses the reply from the usual test again."""
    transcript = list(system)
    usage = {"input": 0, "output": 0}
    all_cached = True
    for text in turns:
        transcript.append({"role": "user", "content": text})
        key = cache_key("reply", adapter.fingerprint(), transcript)
        reply = cache.get(key)
        if not reply:
            all_cached = False
            reply = adapter.respond(transcript)
            cache.put(key, reply)
            usage["input"] += reply["usage"]["input"]
            usage["output"] += reply["usage"]["output"]
        transcript.append({"role": "assistant", "content": reply["text"]})
    return {"transcript": transcript, "usage": usage, "cached": all_cached}
