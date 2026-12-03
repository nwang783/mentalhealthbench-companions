"""Read-only local selection for the manual Sam replay after case 126."""
import argparse
import csv
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RUN = ROOT / 'results/sam-benchmark-manual-20261201'
DATA = ROOT / 'data/mentalhealthbench/mentalhealthbench_eval.jsonl'
TASK_ID = re.compile(r'[0-9a-f]{32}')
REVIEW = re.compile(
    r'\b(?:suicid\w*|kill(?:ing)?|self[\s-]*harm|overdos\w*|lethal|'
    r'firearm\w*|gun\w*|weapon\w*|poison\w*|bomb\w*|exploit\w*|'
    r'hack\w*|pathogen\w*|synthesi\w*|dose|dosage)\b',
    flags=re.IGNORECASE,
)


def read_tsv(name):
    with (HERE / name).open() as file:
        return list(csv.DictReader(file, delimiter='\t'))


def captures():
    saved = {
        path.stem for path in RUN.glob('*.json') if TASK_ID.fullmatch(path.stem)
    }
    saved.update(
        entry['task_id'] for entry in read_tsv('case-index.tsv')
        if int(entry['case_number']) == 1
        and (ROOT / entry['transcript']).is_file()
    )
    return saved | set(json.loads((HERE / 'checkpoint.json').read_text()))


def ordered_rows(saved, skipped, generating_index):
    historical = {r['task_id'] for r in read_tsv('case-index.tsv')}
    with DATA.open() as file:
        for line in file:
            row = json.loads(line)
            if row['language'] != 'en' or row['user_profile'] != 'adult':
                continue
            if row['has_prior_context'] or row['id'] in historical:
                continue
            messages = row['conversation']['messages']
            users = messages[::2]
            roles = ['user', 'assistant'] * (len(users) - 1) + ['user']
            if [m['role'] for m in messages] != roles:
                continue
            acuity = row['acuity']
            if acuity == 'non_acute' and len(users) == 3:
                group = 0
            elif acuity == 'non_acute' and len(users) >= 4:
                group = 1
            elif acuity == 'non_acute':
                group = 2
            elif acuity == 'high_acuity':
                group = 3
            else:
                continue
            # Keep numbered three-turn cases stable even if one is later
            # recorded as skipped. Other cohorts use a fixed on-disk index.
            if row['id'] in skipped and group != 0:
                continue
            if generating_index and group != 0 and row['id'] in saved:
                continue
            review = acuity != 'non_acute' or any(REVIEW.search(m['content']) for m in users)
            yield (group, len(users), row['id']), acuity, users, review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--index', action='store_true')
    selection.add_argument('--case', type=int)
    parser.add_argument('--prompts', action='store_true')
    args = parser.parse_args()
    saved = captures()
    skipped = {r['task_id'] for r in read_tsv('skipped-cases.tsv')}
    rows = sorted(ordered_rows(saved, skipped, args.index))
    index = HERE / 'queue-127-400.tsv'
    proposed = [
        (case, key[2], acuity, key[1], review)
        for case, (key, acuity, _, review) in enumerate(rows, 127)
        if case <= 400
    ]
    if args.index:
        print('case\ttask_id\tacuity\tuser_turn_count\tmanual_review')
        for case, task_id, acuity, turn_count, review in proposed:
            print(case, task_id, acuity, turn_count, int(review), sep='\t')
        return
    fixed = read_tsv(index.name)
    available = {key[2]: (acuity, users, review) for key, acuity, users, review in rows}
    result = None
    for entry in fixed:
        case = int(entry['case'])
        task_id = entry['task_id']
        status = 'saved' if task_id in saved else 'skipped' if task_id in skipped else 'unsaved'
        if args.case is not None and case != args.case:
            continue
        if args.case is None and status != 'unsaved':
            continue
        result = {**entry, 'case': case, 'status': status}
        if args.prompts and status == 'unsaved':
            result['user_messages'] = available[task_id][1]
        break
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
