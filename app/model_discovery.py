"""Session-only discovery, limited to audited model-list endpoints."""
import hashlib
import hmac
import secrets
import time
from threading import Lock

from provider_catalog import PRESETS
from review_https import KEY, ReviewError, discover

_INTERVAL=6*60*60

class ModelDiscovery:
    def __init__(self,online,allowed):
        self.online,self.allowed=online,allowed
        self._salt=secrets.token_bytes(32)
        self._lock=Lock()
        self._seen={}
        self._generation=0

    def cancel(self):
        self._generation+=1

    def clear(self):
        self.cancel()
        self._seen.clear()

    def refresh(self,d):
        if not isinstance(d.get('preset'),str) or not isinstance(d.get('profile',''),str):
            raise ReviewError('型号查询无效。')
        p=PRESETS.get(d['preset'])
        auto=d.get('auto')
        if d.get('authorized') is not True or type(auto) is not bool or not self.allowed():
            raise ReviewError('请结束作答并单独同意查询服务商型号。')
        if not p or not p['modelsPath']:
            raise ReviewError('此服务商未启用官方型号列表查询。')
        key=d.get('key','')
        if not isinstance(key,str) or (auto and key):
            raise ReviewError('自动刷新仅使用已保存到本次会话的密钥。')
        key=key or self.online.catalog_key(p['baseUrl'],d.get('profile',''))
        if not KEY.fullmatch(key):
            raise ReviewError('请为当前服务商填写本次会话的密钥。')
        ref=hmac.digest(self._salt,key.encode(),hashlib.sha256)
        bucket=p['baseUrl'],ref
        if not self._lock.acquire(False):
            raise ReviewError('已有型号查询进行中。')
        try:
            revision=self.online.catalog_revision()
            generation=self._generation
            def guard(action):
                if not self.allowed() or self._generation!=generation or self.online.catalog_revision()!=revision:
                    raise ReviewError('查询已取消。')
                return action()
            guard(lambda:None)
            now=time.monotonic()
            prev=self._seen.get(bucket)
            if auto and prev and now-prev[0]<_INTERVAL:
                return dict(models=prev[1],cached=True)
            if prev and now-prev[0]<5:
                return dict(models=prev[1],cached=True)
            if len(self._seen)>=64 and bucket not in self._seen:
                self._seen.pop(next(iter(self._seen)))
            self._seen[bucket]=(now,prev[1] if prev else [])
            models=discover(p['id'],key,guard)
            guard(lambda:None)
            self._seen[bucket]=(now,models)
            return dict(models=models,cached=False)
        finally:
            self._lock.release()
