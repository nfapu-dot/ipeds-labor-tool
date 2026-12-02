"""
tests/test_auth_cas.py — optional single sign-on: the protocol pieces and the
app's gate. No network: CAS replies are canned.
"""
from __future__ import annotations

import os
import sys
import urllib.parse

from streamlit.testing.v1 import AppTest

from _helpers import SRC, run_all

import auth_cas  # noqa: E402

APP = str(SRC / 'app_v2.py')
CAS = 'https://cas.example.edu/cas'
BASE = 'https://tool.example.edu'

GOOD = '''<cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
  <cas:authenticationSuccess><cas:user>jdoe</cas:user></cas:authenticationSuccess>
</cas:serviceResponse>'''
BAD = '''<cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
  <cas:authenticationFailure code="INVALID_TICKET">Ticket not recognized</cas:authenticationFailure>
</cas:serviceResponse>'''


def test_off_unless_the_host_sets_a_server() -> None:
    assert auth_cas.config({}) is None
    assert auth_cas.config({'CAS_SERVER_URL': '  '}) is None
    cfg = auth_cas.config({'CAS_SERVER_URL': CAS + '/', 'APP_BASE_URL': BASE + '/', 'CAS_ALLOWED_USERS': 'JDoe, asmith'})
    assert cfg == {'server': CAS, 'base_url': BASE, 'allowed': ['jdoe', 'asmith']}


def test_reply_parsing() -> None:
    assert auth_cas.parse_validation(GOOD) == 'jdoe'
    assert auth_cas.parse_validation(BAD) is None
    assert auth_cas.parse_validation('not xml at all') is None
    assert auth_cas.parse_validation('<cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas"/>') is None


def test_service_address_is_stable_and_never_carries_the_ticket() -> None:
    before = auth_cas.service_url(BASE, {'st': 'CA', 'cip': '51.2308', 'mode': 'state'})
    after = auth_cas.service_url(BASE, {'mode': 'state', 'cip': '51.2308', 'st': 'CA', 'ticket': 'ST-1'})
    assert before == after == f'{BASE}/?cip=51.2308&mode=state&st=CA'
    assert auth_cas.service_url(BASE, {}) == f'{BASE}/'
    assert auth_cas.service_url(BASE, {'ids': '1,2'}) == f'{BASE}/?ids=1%2C2'


def test_login_link_points_back_to_the_report() -> None:
    service = auth_cas.service_url(BASE, {'cip': '51.2308'})
    url = auth_cas.login_url(CAS, service)
    assert url.startswith(f'{CAS}/login?service=')
    assert urllib.parse.unquote(url.split('service=')[1]) == service


def test_ticket_is_checked_with_the_server() -> None:
    seen = {}

    def fetch(url):
        seen['url'] = url
        return GOOD
    service = auth_cas.service_url(BASE, {'cip': '51.2308'})
    assert auth_cas.validate_ticket(CAS, service, 'ST-123', fetch) == 'jdoe'
    query = urllib.parse.parse_qs(urllib.parse.urlparse(seen['url']).query)
    assert seen['url'].startswith(f'{CAS}/serviceValidate?')
    assert query == {'service': [service], 'ticket': ['ST-123']}
    assert auth_cas.validate_ticket(CAS, service, 'ST-bad', lambda url: BAD) is None

    def unreachable(url):
        raise OSError('network down')
    assert auth_cas.validate_ticket(CAS, service, 'ST-123', unreachable) is None, 'no answer means not signed in'
    assert 'could not be reached (OSError)' in auth_cas.last_failure
    auth_cas.validate_ticket(CAS, service, 'ST-secret-value', lambda url: BAD)
    assert 'INVALID_TICKET' in auth_cas.last_failure and 'ST-secret-value' not in auth_cas.last_failure
    auth_cas.validate_ticket(CAS, service, 'ST-123', fetch)
    assert auth_cas.last_failure == ''


def test_ticket_check_identifies_the_app() -> None:
    """APU's sign-in server refuses Python's default request label; the check must name the app."""
    import urllib.request
    seen = {}

    class _Reply:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return GOOD.encode()

    def fake_urlopen(request, timeout=None):
        seen['agent'] = request.get_header('User-agent')
        return _Reply()
    real = urllib.request.urlopen
    urllib.request.urlopen = fake_urlopen
    try:
        assert auth_cas.validate_ticket(CAS, f'{BASE}/', 'ST-1') == 'jdoe'
    finally:
        urllib.request.urlopen = real
    assert seen['agent'] == auth_cas.USER_AGENT
    assert 'ipeds-labor-tool' in seen['agent'] and 'Python-urllib' not in seen['agent']


def test_optional_list_of_accounts() -> None:
    assert auth_cas.is_allowed('anyone', [])
    assert auth_cas.is_allowed('JDoe', ['jdoe']) and not auth_cas.is_allowed('other', ['jdoe'])


# ---------------------------------------------------------------------------
# The gate in the app
# ---------------------------------------------------------------------------

class _signed_in_host:
    """Run the app as a host with sign-in on; put everything back afterwards."""
    def __init__(self, validate=None, allowed=''):
        self.env = {'CAS_SERVER_URL': CAS, 'APP_BASE_URL': BASE, 'CAS_ALLOWED_USERS': allowed}
        self.validate = validate

    def __enter__(self):
        self.saved_env = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.saved_validate = auth_cas.validate_ticket
        if self.validate is not None:
            auth_cas.validate_ticket = self.validate
        return self

    def __exit__(self, *exc):
        for k, v in self.saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        auth_cas.validate_ticket = self.saved_validate


def _run(**params) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=900)
    for k, v in params.items():
        at.query_params[k] = v
    at.run()
    assert not at.exception, [str(e.value)[:300] for e in at.exception]
    return at


def test_nothing_is_shown_before_sign_in() -> None:
    with _signed_in_host():
        at = _run(mode='state', st='CA', cip='51.2308')
    assert not at.tabs and not at.metric and not at.dataframe, 'no report content before sign-in'
    assert not at.sidebar.button, 'no controls before sign-in'
    links = [m.value for m in at.markdown if 'Sign in with APU' in m.value]
    assert len(links) == 1 and f'{CAS}/login?service=' in links[0]
    # The sign-in link returns the visitor to the report they were sent.
    assert urllib.parse.quote(f'{BASE}/?cip=51.2308&mode=state&st=CA', safe='') in links[0]


def test_a_good_ticket_opens_the_report_and_leaves_the_address_clean() -> None:
    calls = []

    def validate(server, service, ticket, fetch=None):
        calls.append((server, service, ticket))
        return 'jdoe'
    with _signed_in_host(validate):
        at = _run(mode='state', st='CA', cip='51.2308', ticket='ST-abc')
    assert calls == [(CAS, f'{BASE}/?cip=51.2308&mode=state&st=CA', 'ST-abc')]
    assert at.tabs, 'the shared report opens after sign-in'
    assert 'ticket' not in at.query_params
    assert any('Signed in as jdoe' in c.value for c in at.sidebar.caption)


def test_a_bad_ticket_stays_at_the_sign_in_page() -> None:
    with _signed_in_host(lambda *a, **k: None):
        at = _run(cip='51.2308', ticket='ST-forged')
    assert not at.tabs and any('Sign in with APU' in m.value for m in at.markdown)
    assert 'ticket' not in at.query_params
    assert any('could not be confirmed' in w.value for w in at.warning)


def test_account_list_is_enforced() -> None:
    with _signed_in_host(lambda *a, **k: 'outsider', allowed='jdoe,asmith'):
        at = _run(cip='51.2308', ticket='ST-abc')
    assert not at.tabs
    assert any('does not have access' in w.value for w in at.warning)


def test_sign_in_is_off_elsewhere() -> None:
    """With no server set (Hugging Face, a local run) the app opens as before."""
    assert 'CAS_SERVER_URL' not in os.environ
    at = _run(mode='state', st='CA', cip='51.2308')
    assert at.tabs and not any('Sign in with APU' in m.value for m in at.markdown)


def test_campus_copy_ships_with_sign_in_off() -> None:
    """
    The campus copy sits on APU's network and serves public data, so its image
    must not switch sign-in on. Turning it on is a platform setting.
    """
    lines = (SRC.parent / 'Containerfile').read_text().splitlines()
    live = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith('#')]
    assert not any('CAS_SERVER_URL' in ln or 'APP_BASE_URL' in ln for ln in live)


if __name__ == '__main__':
    sys.exit(run_all(globals()))
