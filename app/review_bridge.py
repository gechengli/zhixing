"""Adapter for the v4.6 service module. No global route changes."""
import json
from review_api import OnlineReview


def attach(service, answering, enabled):
    """answering and enabled must be authoritative server-side predicates."""
    def blocked():
        return (answering() is not False or service.BUSY.locked()
                or service.TIMERS.review_blocked() is not False)

    def record(qid,at):
        with service.LOCK:
            raw=service.readfile(service.HOME/'progress.json',service.MAX)
            state=json.loads(raw.decode('utf-8-sig'))
            matches=[r for r in state.get('history',[]) if r.get('id')==qid and r.get('at')==at]
            if len(matches)!=1 or matches[0].get('ok') is not False:
                return None
            return service.wrong_review.from_record(service.LIB,state,qid,at)[0]
    return OnlineReview(service.HOME,blocked,record,enabled)


import provider_catalog
PRESETS = {k:p['id'] for k,p in provider_catalog.EXACT.items()}


def cards(state):
    return [dict(id=p['id'],label=p['name'],baseUrl=p['base_url'],model=p['model'],
                 preset=(provider_catalog.preset_for(p['base_url'],p['model']) or {}).get('id','custom'),hasKey=p['has_key'])
            for p in state['profiles']]


def preview_card(preview):
    return dict(destination=preview['recipient'],model=preview['model'],
                preview=preview['payload'],previewId=preview['token'])

