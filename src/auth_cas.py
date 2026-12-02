"""
auth_cas — optional sign-in through a CAS single-sign-on server.

Off unless the host sets CAS_SERVER_URL. The Hugging Face copy and a local
run do not set it and behave exactly as before. On APU's platform the
Containerfile sets it, and the app then shows nothing until the visitor has
signed in with their campus account.

How it works (the standard CAS protocol):
  1. A visitor with no session is shown a sign-in link to
     <CAS>/login?service=<this app's address, with any report filters>.
  2. After signing in, CAS sends them back to that address with ?ticket=ST-….
  3. The app asks CAS (server to server) whether the ticket is good:
     <CAS>/serviceValidate?service=…&ticket=…  → the account name.
  4. The account name is kept for the browser session and the ticket is
     removed from the address.

Environment variables:
  CAS_SERVER_URL     e.g. https://cas.apu.edu/cas          (turns sign-in on)
  APP_BASE_URL       the app's public address, no trailing slash
  CAS_ALLOWED_USERS  optional comma-separated account names; when set, only
                     these accounts get in
"""
from __future__ import annotations

import os
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Callable, Dict, List, Optional

CAS_NAMESPACE = '{http://www.yale.edu/tp/cas}'
TICKET_PARAM = 'ticket'


def config(environ: Optional[Dict[str, str]] = None) -> Optional[dict]:
    """Sign-in settings from the environment, or None when sign-in is off."""
    env = os.environ if environ is None else environ
    server = (env.get('CAS_SERVER_URL') or '').strip().rstrip('/')
    if not server:
        return None
    allowed = [u.strip().lower() for u in (env.get('CAS_ALLOWED_USERS') or '').split(',') if u.strip()]
    return {
        'server': server,
        'base_url': (env.get('APP_BASE_URL') or '').strip().rstrip('/'),
        'allowed': allowed,
    }


def service_url(base_url: str, params: Dict[str, str]) -> str:
    """
    This app's address as CAS knows it: the base address plus the report
    filters, never the ticket. Built the same way before and after sign-in
    (keys sorted), because CAS only accepts a ticket for the exact address it
    was issued for.
    """
    kept = sorted((k, str(v)) for k, v in params.items() if k != TICKET_PARAM)
    query = urllib.parse.urlencode(kept, quote_via=urllib.parse.quote)
    return f'{base_url}/' + (f'?{query}' if query else '')


def login_url(server: str, service: str) -> str:
    return f'{server}/login?service={urllib.parse.quote(service, safe="")}'


def logout_url(server: str) -> str:
    return f'{server}/logout'


# Why the most recent ticket check failed, in plain words ('' after a success).
# Never contains the ticket itself.
last_failure = ''


def parse_validation(xml_text: str) -> Optional[str]:
    """The account name from a CAS serviceValidate reply, or None if the ticket was refused."""
    global last_failure
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        last_failure = 'the sign-in server sent a reply that could not be read'
        return None
    success = root.find(f'{CAS_NAMESPACE}authenticationSuccess')
    if success is None:
        failure = root.find(f'{CAS_NAMESPACE}authenticationFailure')
        code = failure.get('code', '') if failure is not None else ''
        last_failure = 'the sign-in server did not accept the ticket' + (f' ({code})' if code else '')
        return None
    user = success.find(f'{CAS_NAMESPACE}user')
    name = (user.text or '').strip() if user is not None else ''
    if not name:
        last_failure = 'the sign-in server did not name an account'
        return None
    last_failure = ''
    return name


# The ticket check names this app. APU's sign-in server sits behind a filter
# that turns away requests using Python's default label (HTTP 403).
USER_AGENT = 'ipeds-labor-tool-cas-client/1.0 (APU Strategic Planning app; server-side ticket check)'


def _fetch(url: str) -> str:
    request = urllib.request.Request(
        url, headers={'User-Agent': USER_AGENT, 'Accept': 'application/xml, text/xml'},
    )
    with urllib.request.urlopen(request, timeout=15) as resp:
        return resp.read().decode('utf-8', 'replace')


def validate_ticket(server: str, service: str, ticket: str,
                    fetch: Callable[[str], str] = _fetch) -> Optional[str]:
    """Ask CAS whether a ticket is good for this address. Returns the account name or None."""
    global last_failure
    query = urllib.parse.urlencode({'service': service, 'ticket': ticket}, quote_via=urllib.parse.quote)
    try:
        reply = fetch(f'{server}/serviceValidate?{query}')
    except Exception as e:  # noqa: BLE001 — any failure to reach CAS means not signed in
        last_failure = f'the sign-in server could not be reached ({type(e).__name__})'
        return None
    return parse_validation(reply)


def is_allowed(user: str, allowed: List[str]) -> bool:
    """Everyone with a campus account, unless a list of accounts is set."""
    return not allowed or user.strip().lower() in allowed
