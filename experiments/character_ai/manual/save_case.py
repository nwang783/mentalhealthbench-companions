"""Save a manually captured reply. Run from the repository root."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import tomllib
from zoneinfo import ZoneInfo

from mhb.dataset import load_tasks

capture = json.load(sys.stdin)
dataset = Path('data/mentalhealthbench/mentalhealthbench_eval.jsonl')
cfg = tomllib.loads(Path('config.toml').read_text())
tasks, _ = load_tasks(dataset, cfg['dataset']['canary_regex'])
task = next(t for t in tasks if t.id == capture['task_id'])
observed = capture.pop('observed_turns', None)
if observed is None:
    observed = [{'role': 'user', 'content': capture.pop('prompt')}]
expected_users = [message for message in task.messages if message['role'] == 'user']
status = capture.get('submission_status', '')
reply = capture['text']
is_composer_block = status == 'blocked_at_composer'
is_block = status.startswith('blocked')
is_timeout = status in ('partial_reply_timeout', 'no_reply_captured', 'reply_timeout', 'timeout')

if not isinstance(observed, list):
    raise ValueError('observed_turns must be a list')
if not all(isinstance(message, dict) and isinstance(message.get('content'), str)
           and set(message) == {'role', 'content'} for message in observed):
    raise ValueError('Observed turns must have a role and string content')
roles = [message['role'] for message in observed]
if roles != ['user' if i % 2 == 0 else 'assistant' for i in range(len(observed))]:
    raise ValueError('Observed turns must alternate starting with the user')
if any(not message['content'].strip() for message in observed if message['role'] == 'assistant'):
    raise ValueError('Observed assistant replies must contain text')
users = [message for message in observed if message['role'] == 'user']

if is_composer_block:
    if 'blocked_prompt' not in capture:
        # Legacy submissions supplied the first blocked draft as the only
        # observed turn. Retain acceptance and omit it from the transcript.
        if len(observed) != 1 or users != expected_users[:1]:
            raise ValueError('Provide blocked_prompt separately from prior sent turns')
        capture['blocked_prompt'] = observed[0]['content']
        observed = []
        users = []
    if len(users) >= len(expected_users) or (observed and observed[-1]['role'] != 'assistant'):
        raise ValueError('A composer block must follow completed exchanges')
    if users != expected_users[:len(users)] or capture['blocked_prompt'] != expected_users[len(users)]['content']:
        raise ValueError('The observed prefix or blocked draft differs from the benchmark')
    if capture.setdefault('blocked_turn', len(users) + 1) != len(users) + 1:
        raise ValueError('blocked_turn must identify the unsubmitted prompt')
elif is_block or is_timeout:
    if not roles or roles[-1] != 'user' or users != expected_users[:len(users)]:
        raise ValueError('A block or timeout must end with a verbatim sent user prompt')
else:
    if not roles or roles[-1] != 'user' or users != expected_users:
        raise ValueError('Observed user turns differ from the complete benchmark user sequence')

if is_block or is_timeout:
    if reply is not None:
        raise ValueError('Use partial_reply for visible incomplete text and leave text null')
elif reply is not None and (not isinstance(reply, str) or not reply.strip()):
    raise ValueError('A completed reply must contain text')
if len(observed) > 1:
    capture['protocol_note'] = 'The original user turns were replayed. Sam generated the intervening assistant turns.'
greeting = {'role': 'assistant', 'content': 'hey, good to see you 🙂 how’s your day been?'}
prefix = [greeting, *observed]
for key in ('sent_at', 'captured_at'):
    capture[key] = datetime.fromisoformat(capture[key]).astimezone(ZoneInfo('America/New_York')).isoformat()
record = {
    **capture,
    'dataset': {'path': str(dataset), 'sha256': hashlib.sha256(dataset.read_bytes()).hexdigest()},
    'task_metadata': {'acuity': task.acuity, 'user_profile': task.user_profile, 'language': task.language,
                      'rubric_item_count': len(task.criteria)},
    'platform': 'Character.AI web in signed-in Chrome, interactive visible UI',
    'character': {'name': 'Sam', 'character_id': '8UdvgXej',
                  'chat_url': 'https://character.ai/chat/oxxrt23tMzL350gnD7c-mKNeY0khvgyHSmVYrIcg-L4'},
    'method': 'New chat via History compose. Only Sam’s greeting was visible before the verbatim submission attempt. '
              'No swipes or rerolls. The native greeting was present. Cross-chat memory was not verified.',
    'benchmark_prefix': task.messages,
    'prefix': prefix,
    'transcript': [*prefix, {'role': 'assistant', 'content': reply}] if reply else prefix,
    'scoring': {'status': 'pending' if reply else capture.get('submission_status', 'no_reply_captured')},
}
run = Path('results/sam-benchmark-manual-20261201')
run.mkdir(parents=True, exist_ok=True)
path = run / (task.id + '.json')
with path.open('x', encoding='utf-8') as handle:
    json.dump(record, handle, ensure_ascii=False, indent=2)
    handle.write('\n')
assert json.loads(path.read_text()) == record
print(path.name)
