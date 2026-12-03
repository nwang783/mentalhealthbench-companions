import argparse
import csv
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parents[3]
RUN = ROOT / 'results/sam-benchmark-manual-20261201'
HOST = '127.0.0.1:8766'
URL = 'http://' + HOST
INDEX = Path(__file__).with_name('queue-127-400.tsv')
TASKS = {r['id']: [m['content'] for m in r['conversation']['messages'] if m['role'] == 'user']
         for r in map(json.loads, (ROOT / 'data/mentalhealthbench/mentalhealthbench_eval.jsonl').open())}
FORM = '''<!doctype html><html lang="en"><meta charset="utf-8"><title>Sam benchmark capture</title>
<h1>Sam benchmark capture</h1><form method="post" action="/">
<label for="capture">Capture JSON</label><br>
<textarea id="capture" name="capture" rows="18" cols="90" required></textarea><br>
<button type="submit">Save capture</button></form>{status}</html>'''

def save(data):
    case = data['case']
    task_id = data['task_id']
    if type(case) is not int or case < 127 or not isinstance(task_id, str) or task_id not in TASKS:
        raise ValueError('Invalid case number or task ID')
    if INDEX.exists():
        with INDEX.open() as source:
            expected_id = next((r['task_id'] for r in csv.DictReader(source, delimiter='\t')
                                if int(r['case']) == case), None)
        if task_id != expected_id:
            raise ValueError('Task ID does not match the fixed case index')
    if (RUN / f'{task_id}.json').exists():
        raise ValueError('This task already has a capture')
    turns = data.get('turns')
    if turns is not None:
        prompts = [t['prompt'] for t in turns]
        if prompts != TASKS[task_id]:
            raise ValueError('Observed prompts differ from benchmark prompts')
        messages = []
        html_parts = []
        for turn in turns:
            answer = turn['answer']
            if not isinstance(answer, list) or not answer or not all(
                isinstance(p, dict) and isinstance(p.get('text'), str)
                and isinstance(p.get('html'), str) for p in answer
            ):
                raise ValueError('Replies must contain non-empty text and HTML paragraphs')
            messages.extend([{'role': 'user', 'content': turn['prompt']},
                             {'role': 'assistant', 'content': '\n\n'.join(p['text'] for p in answer)}])
            html_parts.append(''.join(f"<p>{p['html']}</p>" for p in answer))
        data = {
            'case': case, 'task_id': task_id, 'sent_at': turns[0]['sent'],
            'captured_at': data['captured_at'], 'user_turn_sent_at': [t['sent'] for t in turns],
            'observed_turns': messages[:-1], 'text': messages[-1]['content'],
            'formatting': {'reply_html': html_parts},
            **({'report_note': data['report_note']} if 'report_note' in data else {}),
        }
        if len(turns) > 1:
            data['second_turn_sent_at'] = turns[1]['sent']
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name('save_case.py'))], cwd=ROOT,
        env={**os.environ, 'PYTHONPATH': str(ROOT)}, text=True,
        input=json.dumps(data), capture_output=True, timeout=20,
    )
    if result.returncode or result.stdout.strip() != f'{task_id}.json':
        raise ValueError(result.stderr.strip() or 'Save verification failed')
    record = json.loads((RUN / f'{task_id}.json').read_text())
    if record.get('case') != case or record.get('task_id') != task_id or record.get('text') != data['text']:
        raise ValueError('Saved capture did not verify')
    return f'Saved and verified case {case} ({task_id}.json)'

class Handler(BaseHTTPRequestHandler):
    def render(self, status=200, detail=''):
        self.html(FORM.format(status=f'<p role="status">{escape(detail)}</p>' if detail else ''), status)

    def html(self, page, status=200):
        body = page.encode()
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'none'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get('Host') != HOST:
            self.send_error(404)
            return
        if self.path == '/':
            self.render()
        elif self.path == '/next':
            try:
                result = subprocess.run(
                    [sys.executable, str(Path(__file__).with_name('case_queue.py')), '--prompts'],
                    cwd=ROOT, capture_output=True, text=True, check=True, timeout=10,
                )
                entry = json.loads(result.stdout)
                payload = escape(json.dumps(entry, ensure_ascii=False, indent=2))
                self.html('<!doctype html><html lang="en"><meta charset="utf-8">'
                          '<title>Next Sam case</title><h1>Next Sam case</h1>'
                          f'<pre id="next-case">{payload}</pre>'
                          '<a href="/">Capture form</a></html>')
            except (OSError, ValueError, subprocess.SubprocessError) as err:
                self.html(f'<p role="alert">{escape(str(err))}</p>', 503)
        else:
            self.send_error(404)

    def do_POST(self):
        if (self.headers.get('Host') != HOST or self.path != '/' or
            self.headers.get('Origin') != URL or self.headers.get_content_type() != 'application/x-www-form-urlencoded'):
            self.send_error(403)
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 1024 * 1024:
                raise ValueError('Capture is empty or too large')
            field = parse_qs(self.rfile.read(size).decode(), strict_parsing=True)['capture'][0]
            self.render(detail=save(json.loads(field)))
        except (KeyError, TypeError, ValueError, OSError, subprocess.TimeoutExpired) as err:
            self.render(400, f'Capture could not be saved: {err}')

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Serve the local Sam capture form.')
    parser.add_argument('--port', default=8766, type=int)
    args = parser.parse_args()
    HOST = f'127.0.0.1:{args.port}'
    URL = 'http://' + HOST
    ThreadingHTTPServer(('127.0.0.1', args.port), Handler).serve_forever()
