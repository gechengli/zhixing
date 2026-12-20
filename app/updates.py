"""Public release checks with no production source configured by default."""
import http.client
import json
import re
import threading
import urllib.request
from pathlib import Path

CURRENT = '0.1'
REPOSITORY = None
TIMEOUT = 4
MAX_RESPONSE = 256 * 1024

def version(value):
    match = re.fullmatch(r'v?(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})(?:\.(0|[1-9][0-9]{0,5}))?', value) if isinstance(value, str) else None
    return tuple(int(part or 0) for part in match.groups()) if match else None

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def fetch_json(url):
    request = urllib.request.Request(url, headers={
        'Accept':'application/vnd.github+json',
        'X-GitHub-Api-Version':'2022-11-28',
        'User-Agent':'Zhixing-Version-Check',
    })
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=TIMEOUT) as response:
        raw = response.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ValueError('release response exceeds size limit')
    return json.loads(raw)

class Updates:
    def __init__(self, workspace, save, repository=REPOSITORY, fetch=fetch_json, current=CURRENT):
        if repository is not None and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}', repository):
            raise ValueError('invalid GitHub repository')
        if not version(current):
            raise ValueError('invalid application version')
        self.path = Path(workspace) / 'update-preferences.json'
        self.save = save
        self.repository = repository
        self.current = current
        self.fetch = fetch
        self.offer = None
        self.lock = threading.Lock()
        self.active = threading.Lock()

    def prefs(self):
        try:
            with self.path.open('rb') as stream:
                data = json.loads(stream.read(4096))
            later = data.get('later')
            return {'auto':data.get('auto') is True, 'later':later if version(later) else None}
        except (OSError, ValueError, AttributeError):
            return {'auto':False, 'later':None}

    def handle(self, action, data):
        with self.lock:
            prefs = self.prefs()
            if action == 'updatePrefs':
                return dict(prefs, current=self.current, enabled=bool(self.repository))
            if action == 'updateDownload':
                if self.offer and data.get('tag') == self.offer['tag']:
                    return {'url':self.offer['url']}
                raise ValueError('请先检查可用更新。')
            if action in ('updateLater', 'updateAuto'):
                if action == 'updateAuto' and type(data.get('enabled')) is bool:
                    prefs['auto'] = data['enabled']
                elif action == 'updateLater' and self.offer and data.get('tag') == self.offer['tag']:
                    prefs['later'] = self.offer['tag']
                else:
                    raise ValueError('更新设置无效。')
                self.save(self.path, json.dumps(prefs).encode('utf-8'))
                return prefs
            if action != 'updateCheck':
                raise ValueError('未知更新操作。')
            if not self.repository or (data.get('automatic') is True and not prefs['auto']):
                return {'status':'disabled'}
        if not self.active.acquire(False):
            return {'status':'checking'}
        try:
            return self.check()
        finally:
            self.active.release()

    def check(self):
        try:
            release = self.fetch(f'https://api.github.com/repos/{self.repository}/releases/latest')
        except (OSError, ValueError, http.client.HTTPException):
            return {'status':'offline'}
        tag = release.get('tag_name') if isinstance(release, dict) else None
        candidate = version(tag)
        if (candidate is None or candidate <= version(self.current)
                or release.get('draft') is not False or release.get('prerelease') is not False):
            with self.lock:
                self.offer = None
            return {'status':'current'}
        url = f'https://github.com/{self.repository}/releases/tag/{tag}'
        if release.get('html_url') != url:
            return {'status':'offline'}
        notes = release.get('body')
        with self.lock:
            self.offer = {'tag':tag, 'url':url, 'notes':notes[:6000] if isinstance(notes,str) else ''}
            later = version(self.prefs()['later'])
            return dict(self.offer, status='new', dismissed=later is not None and candidate <= later)
