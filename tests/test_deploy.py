"""
tests/test_deploy.py — the deploy script's rules: what goes to the Space, what
stays home, and what counts as changed. No network.
"""
from __future__ import annotations

import sys

from _helpers import PROJECT_ROOT, run_all

sys.path.insert(0, str(PROJECT_ROOT / 'scripts'))
import deploy_space as ds  # noqa: E402


def test_tests_and_secrets_never_go_to_the_space() -> None:
    tracked = [
        'src/app_v2.py', 'requirements.txt', 'Dockerfile', 'README.md',
        'data/processed/c2025_a.parquet', 'data/raw_labor/oews/national_M2025_dl.xlsx',
        'tests/test_combine.py', 'tests/fixtures/v1_baseline.xlsx', '.env', '.env.example',
        'Launch IPEDS Tool v2.command', '.gitignore', 'data/raw/c2025_a.csv', 'data/raw/c2024_a_rv.csv',
        'data/raw_labor/oews/oesm25nat.zip', 'Claude outputs/refresh_log.md', 'CLAUDE.md',
        'scripts/deploy_space.py', 'data/raw/hd2025.csv', '.github/workflows/tests.yml', 'Containerfile',
        'scripts/run_tests.py', 'scripts/report_fingerprint.py', 'tested-versions.txt',
    ]
    assert ds.files_to_deploy(tracked) == [
        'Dockerfile', 'README.md', 'data/processed/c2025_a.parquet', 'data/raw/hd2025.csv',
        'data/raw_labor/oews/national_M2025_dl.xlsx', 'requirements.txt', 'src/app_v2.py',
        'tested-versions.txt',
    ]


def test_app_needs_are_in_the_real_file_list() -> None:
    """Everything the running app reads must survive the exclusion rules."""
    import subprocess
    try:
        tracked = ds.tracked_files()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return  # not a git checkout (a plain copy of the folder); nothing to compare
    files = set(ds.files_to_deploy(tracked))
    for needed in ('src/app_v2.py', 'Dockerfile', 'requirements.txt', 'README.md',
                   'config/years.yaml', 'data/dictionary/varlist.xlsx',
                   'data/dictionary/cip_soc_crosswalk.xlsx', 'data/processed/manifest.json'):
        assert needed in files, f'{needed} would not be uploaded'
    assert not [f for f in files if f.startswith('tests/')]
    assert not [f for f in files if f.endswith('.env')]


def test_only_changed_files_are_uploaded() -> None:
    blob = ds.git_blob_sha(b'hello')
    local = {
        'same_small.py': (blob, 'sha256-a'),
        'same_large.parquet': ('blob-b', 'sha256-b'),
        'changed.py': (ds.git_blob_sha(b'new'), 'sha256-c'),
        'new.py': ('blob-d', 'sha256-d'),
    }
    remote = {
        'same_small.py': blob,            # small files: the Space reports the git blob id
        'same_large.parquet': 'sha256-b', # large-file storage: the Space reports sha256
        'changed.py': ds.git_blob_sha(b'old'),
        'gone.py': 'blob-x',
        '.gitattributes': 'blob-y',
    }
    upload, delete = ds.plan(local, remote)
    assert upload == ['changed.py', 'new.py']
    assert delete == ['gone.py'], 'the Space-only .gitattributes must be left alone'


def test_git_blob_id_matches_git() -> None:
    # `git hash-object` of an empty file.
    assert ds.git_blob_sha(b'') == 'e69de29bb2d1d6434b8b29ae775ad8c2e48c5391'


def test_deploy_runs_the_tests_first() -> None:
    """The upload code must come after a test run that can stop it."""
    source = (PROJECT_ROOT / 'scripts' / 'deploy_space.py').read_text()
    tests_at = source.index("'run_tests.py'")
    upload_at = source.index('api.create_commit(')
    assert tests_at < upload_at
    assert "Tests failed. Nothing was uploaded." in source
    assert '--skip-tests' not in source and 'force' not in source.lower()


def test_every_pandas_the_hosts_may_install_is_tested() -> None:
    """requirements.txt may only allow pandas major versions that the GitHub run tests."""
    import re
    line = [ln for ln in (ds.ROOT / 'requirements.txt').read_text().splitlines() if ln.startswith('pandas')][0]
    spec = line.split('#')[0].strip()
    low, high = re.fullmatch(r'pandas>=(\d+)\.\d+,<(\d+)(?:\.0)?', spec).groups()
    allowed = set(range(int(low), int(high)))
    workflow = (ds.ROOT / '.github' / 'workflows' / 'tests.yml').read_text()
    tested = {int(m) for m in re.findall(r'key: pandas(\d+)', workflow)}
    assert allowed == tested, (spec, sorted(tested))
    assert 'report_fingerprint.py --compare' in workflow, 'the two versions must be compared cell by cell'


def _tested_versions() -> dict:
    """Package name → version from tested-versions.txt."""
    from packaging.utils import canonicalize_name
    pins = {}
    for line in (ds.ROOT / 'tested-versions.txt').read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        name, sep, version = line.partition('==')
        assert sep and version and ' ' not in line, f'not an exact version: {line!r}'
        pins[canonicalize_name(name)] = version
    return pins


def test_hosts_install_only_versions_the_github_run_passed_on() -> None:
    """
    Both host images install the exact versions in tested-versions.txt, and
    the GitHub run tests those same versions. Without this a rebuild picks up
    whatever was released that day.
    """
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    pins = _tested_versions()

    # Everything requirements.txt names has a fixed version inside its allowed range.
    needed = [Requirement(ln.split('#')[0].strip())
              for ln in (ds.ROOT / 'requirements.txt').read_text().splitlines()
              if ln.split('#')[0].strip()]
    assert len(needed) >= 8
    for req in needed:
        name = canonicalize_name(req.name)
        assert name in pins, f'{req.name} has no fixed version in tested-versions.txt'
        assert req.specifier.contains(pins[name]), f'{req.name} {pins[name]} is outside {req.specifier}'

    # Both images install with it, in their one install line.
    for image in ('Dockerfile', 'Containerfile'):
        installs = [ln for ln in (ds.ROOT / image).read_text().splitlines() if ln.startswith('RUN pip install')]
        assert len(installs) == 1, (image, installs)
        assert '-r ' in installs[0] and '-c ' in installs[0] and 'tested-versions.txt' in installs[0], installs[0]

    # The GitHub run installs the same file for the hosts' job, compares that
    # job's figures with pandas 2, and keeps the list of what it installed.
    workflow = (ds.ROOT / '.github' / 'workflows' / 'tests.yml').read_text()
    assert 'pip install -r requirements.txt -c tested-versions.txt' in workflow
    assert 'pip freeze > installed-${{ matrix.key }}.txt' in workflow
    hosts_job = workflow[workflow.index('key: pandas3'):].split('- name:')[0]
    assert 'hosts: "yes"' in hosts_job, 'the pandas 3 job is the one that uses the fixed versions'
    assert pins['pandas'].startswith('3.'), pins['pandas']

    # The file reaches the Space, whose build needs it.
    assert ds.files_to_deploy(['tested-versions.txt', 'requirements.txt']) == ['requirements.txt', 'tested-versions.txt']
    assert 'tested-versions.txt' not in (ds.ROOT / '.dockerignore').read_text()


if __name__ == '__main__':
    sys.exit(run_all(globals()))
