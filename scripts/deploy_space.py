"""
scripts/deploy_space.py — the one way to update the live app.

Steps, in order:
  1. Refuse to run with uncommitted changes (what is uploaded must be what is
     committed).
  2. Run the full test suite. Stop if anything fails.
  3. List the committed files the Space needs, compare each with the Space,
     and upload only what differs (one commit). Files that no longer exist
     locally are removed from the Space.
  4. Wait for the Space to rebuild and report whether it is running.

Never `git push` to the Space: its data files sit in Hugging Face large-file
storage. The upload library used here handles that.

Usage:
    python3 scripts/deploy_space.py --dry-run   # show what would change
    python3 scripts/deploy_space.py             # test, upload, wait

Sign in once per machine first:
    python3 -c "from huggingface_hub import login; login()"
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
SPACE_ID = 'nforrey/ipeds-labor-tool'
APP_URL = 'https://nforrey-ipeds-labor-tool.hf.space/'

# Committed files the running app does not need. Everything else that git
# tracks is uploaded.
EXCLUDE = (
    'tests/*', '*.command', '.gitignore', '.gitattributes', '.env', '.env.example',
    '.claude/*', 'CLAUDE.md', 'output/*', 'Claude outputs/*',
    'data/raw/c*_a.csv', 'data/raw/c*_a_rv.csv', 'data/raw_labor/oews/*.zip',
    'scripts/deploy_space.py', 'scripts/run_tests.py', 'scripts/report_fingerprint.py',
    'Containerfile',   # APU platform image; the Space builds from Dockerfile
    '.github/*',       # automated test run on GitHub; not part of the app
)

# Files that exist only on the Space and must be left alone.
SPACE_ONLY = ('.gitattributes',)


def is_excluded(path: str) -> bool:
    return any(fnmatch.fnmatch(path, pattern) for pattern in EXCLUDE)


def files_to_deploy(tracked: Iterable[str]) -> List[str]:
    """Committed files the Space should hold."""
    return sorted(p for p in tracked if p and not is_excluded(p))


def git_blob_sha(data: bytes) -> str:
    """The id git gives a file's content (what the Space reports for small files)."""
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def plan(local: Dict[str, Tuple[str, str]], remote: Dict[str, str]) -> Tuple[List[str], List[str]]:
    """
    Decide what to upload and what to remove.

    local  — path → (git blob sha, sha256) for each file to deploy
    remote — path → the id the Space reports (sha256 for large-file-storage
             files, git blob sha otherwise)

    Returns (upload, delete).
    """
    upload = [p for p, ids in sorted(local.items()) if remote.get(p) not in ids]
    delete = sorted(p for p in remote if p not in local and p not in SPACE_ONLY)
    return upload, delete


def _git(*args: str) -> str:
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def tracked_files() -> List[str]:
    return [p for p in _git('ls-files', '-z').split('\0') if p]


def working_tree_is_clean() -> bool:
    return _git('status', '--porcelain', '--untracked-files=no').strip() == ''


def local_ids(paths: List[str]) -> Dict[str, Tuple[str, str]]:
    out = {}
    for p in paths:
        data = (ROOT / p).read_bytes()
        out[p] = (git_blob_sha(data), hashlib.sha256(data).hexdigest())
    return out


def remote_ids(api) -> Dict[str, str]:
    out = {}
    for item in api.list_repo_tree(SPACE_ID, repo_type='space', recursive=True):
        if not hasattr(item, 'blob_id'):
            continue  # folders
        lfs = getattr(item, 'lfs', None)
        sha256 = (lfs.get('sha256') if isinstance(lfs, dict) else getattr(lfs, 'sha256', None)) if lfs else None
        out[item.path] = sha256 or item.blob_id
    return out


def wait_for_space(api, timeout: int = 900) -> str:
    deadline = time.time() + timeout
    stage = ''
    while time.time() < deadline:
        stage = str(api.get_space_runtime(SPACE_ID).stage)
        print(f'  Space stage: {stage}')
        if stage in ('RUNNING', 'BUILD_ERROR', 'RUNTIME_ERROR', 'CONFIG_ERROR'):
            return stage
        time.sleep(20)
    return stage or 'TIMEOUT'


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Test, then update the Hugging Face Space.')
    parser.add_argument('--dry-run', action='store_true', help='show what would change; upload nothing')
    parser.add_argument('--message', help='commit message (default: the latest git commit subject)')
    args = parser.parse_args(argv)

    if not working_tree_is_clean():
        print('Uncommitted changes found. Commit them first; the Space gets what is committed.',
              file=sys.stderr)
        return 1

    if not args.dry_run:
        print('Step 1 of 3: running the tests…')
        if subprocess.run([sys.executable, str(ROOT / 'scripts' / 'run_tests.py')], cwd=ROOT).returncode != 0:
            print('\nTests failed. Nothing was uploaded.', file=sys.stderr)
            return 1

    from huggingface_hub import CommitOperationAdd, CommitOperationDelete, HfApi
    api = HfApi()
    paths = files_to_deploy(tracked_files())
    upload, delete = plan(local_ids(paths), remote_ids(api))

    print(f'\nStep 2 of 3: {len(upload)} file(s) to upload, {len(delete)} to remove '
          f'({len(paths)} files belong on the Space).')
    for p in upload:
        print(f'  upload  {p}')
    for p in delete:
        print(f'  remove  {p}')
    if args.dry_run:
        print('\nDry run: nothing uploaded.')
        return 0
    if not upload and not delete:
        print('The Space already matches. Nothing to do.')
        return 0

    message = args.message or _git('log', '-1', '--pretty=%s').strip()
    operations = [CommitOperationAdd(path_in_repo=p, path_or_fileobj=str(ROOT / p)) for p in upload]
    operations += [CommitOperationDelete(path_in_repo=p) for p in delete]
    info = api.create_commit(
        repo_id=SPACE_ID, repo_type='space', operations=operations, commit_message=message,
    )
    print(f'Uploaded as Space commit {info.oid[:7]}.')

    print('\nStep 3 of 3: waiting for the Space to rebuild…')
    stage = wait_for_space(api)
    if stage == 'RUNNING':
        print(f'\nLive: {APP_URL}')
        return 0
    print(f'\nThe Space did not come up (stage: {stage}). Read the Logs tab on '
          f'https://huggingface.co/spaces/{SPACE_ID}', file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
