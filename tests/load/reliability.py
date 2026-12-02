"""Repeat fault scenarios in fresh test processes; nonzero exit on any failed round."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ['tests/integration/test_memory.py', 'tests/integration/test_compensation.py',
             'tests/integration/test_crash_process.py', 'tests/integration/test_next_runtime.py',
             'tests/evaluation/test_domain_recovery.py', 'tests/unit/test_reliability.py']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--rounds', type=int, default=5)
    parser.add_argument('--report', default='reliability-results.json')
    args = parser.parse_args()
    if not 1 <= args.rounds <= 1000:
        parser.error('rounds must be between 1 and 1000')
    env = {**os.environ, 'LLM_PROVIDER': 'mock', 'AUTH_MODE': 'demo', 'LLM_JUDGE': 'false'}
    env.pop('RUN_LIVE_LLM', None)
    env.pop('TEST_DATABASE_URL', None)
    rows = []
    for number in range(1, args.rounds + 1):
        start = time.monotonic()
        try:
            result = subprocess.run([sys.executable, '-m', 'pytest', '-q', '--tb=short', *SCENARIOS],
                                    cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
            row = {'round': number, 'passed': result.returncode == 0, 'seconds': time.monotonic()-start,
                   'result': result.stdout[-12000:]}
        except subprocess.TimeoutExpired:
            row = {'round': number, 'passed': False, 'seconds': time.monotonic()-start, 'result': 'round exceeded 120 seconds'}
        rows.append(row)
        print(f"Round {number}: {'passed' if row['passed'] else 'FAILED'}", flush=True)
        if not row['passed']:
            break
    report = {'revision': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
              'working_tree_dirty': bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT)),
              'requested_rounds': args.rounds, 'passed_rounds': sum(row['passed'] for row in rows),
              'scenarios': SCENARIOS, 'results': rows}
    Path(args.report).write_text(json.dumps(report, indent=2)+'\n')
    return 0 if len(rows) == args.rounds and all(row['passed'] for row in rows) else 1


if __name__ == '__main__':
    raise SystemExit(main())
