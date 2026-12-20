"""Shared desktop policy, consent, local models and online review adapter."""
import hashlib
import json
import os
import threading
import ollama_manager
import review_api
import review_bridge
import provider_catalog
from model_discovery import ModelDiscovery

# A missing agreement module must fail closed, not silently accept.
try:
    from agreement import AGREEMENT_TEXT, AGREEMENT_VERSION
except ImportError:
    AGREEMENT_TEXT = ''
    AGREEMENT_VERSION = ''

class Desktop:
    def __init__(self, service):
        self.s = service
        self.path = service.HOME / 'desktop-settings.json'
        self.lock = threading.RLock()
        self.answering = False
        self.exam = None
        self.cancel = threading.Event()
        self.download = {'state':'idle'}
        self.task_path=service.HOME/'model-download.json'
        self.worker=None
        self.quitting=False
        self.preview = None
        self.context = threading.local()
        self.local = ollama_manager.Manager(self.local_permission)
        self.online = review_bridge.attach(service, self.in_progress,
            lambda: self.mode == 'online' or getattr(self.context, 'test', False))
        try:
            settings = json.loads(service.readfile(self.path,16384))
            if not isinstance(settings,dict):
                settings = {}
        except (OSError,ValueError):
            settings = {}
        self.version = AGREEMENT_VERSION
        self.digest = hashlib.sha256(AGREEMENT_TEXT.encode()).hexdigest()
        self.accepted = bool(AGREEMENT_TEXT.strip() and self.version and
            settings.get('agreement') == self.version and settings.get('digest') == self.digest)
        self.catalog=ModelDiscovery(self.online,lambda: self.accepted and not self.blocked())
        self.mode = settings.get('mode','off') if self.accepted else 'off'
        self.model = settings.get('model','') if self.accepted else ''

        self.restored=False

    def restore(self):
        if self.restored:
            return
        try:
            saved=json.loads(self.task_path.read_bytes())
            card=next(c for c in ollama_manager.cards() if c['name']==saved['model'])
            tier=card['id']
            state=saved['state']
            if self.local.installed(tier):
                state='done'
            elif state=='cancelling':
                state='cancelled'
            elif state not in ('failed','cancelled'):
                state='paused'
            self.download=dict(model=card['name'],state=state,total=card['bytes'],
                               done=self.local.available(tier))
        except (OSError,ValueError,TypeError,KeyError,StopIteration):
            pass

        self.restored=True

    def record(self,state):
        self.download=dict(self.download,state=state)
        self.s.atomic(self.task_path,json.dumps(self.download).encode())

    def active(self):
        return self.download['state'] in ('running','pausing','cancelling')

    def stop_download(self,cancel=False):
        with self.lock:
            if self.download['state']=='running':
                self.cancel.set()
                self.record('cancelling' if cancel else 'pausing')
            elif cancel and self.download['state'] in ('paused','failed'):
                self.record('cancelled')

    def in_progress(self):
        return self.answering or bool(self.exam and self.exam.poll())

    def blocked(self):
        return self.in_progress() or self.s.BUSY.locked() or self.s.TIMERS.review_blocked()

    def skip_update(self):
        try:
            return self.active() or self.blocked() or self.s.UPDATES.active.locked()
        except Exception:
            return True

    def local_permission(self):
        return self.accepted and not self.blocked() and getattr(self.context,'authorized',False)

    def cards(self):
        result = []
        for item in ollama_manager.cards():
            size = f"{item['bytes']:,} 字节 · {item['quant']} · 显存{item['memory_estimate']} · {item['destination']}"
            result.append(dict(item, sizeLabel=size, installed=self.local.installed(item['id']),
                               downloadable=os.name=='nt' and self.accepted))
        return result

    def status(self):
        with self.lock:
            self.restore()
        state = self.online.handle(dict(action='onlineReview',op='status'))
        return dict(required=not self.accepted, agreementText=AGREEMENT_TEXT,
                    version=self.version, mode=self.mode, selectedModel=self.model,
                    profiles=review_bridge.cards(state),activeProfile=state['active'],
                    providerPresets=provider_catalog.public(),localModels=self.cards(), download=self.download)

    def save(self,mode,model):
        settings = dict(agreement=self.version,digest=self.digest,mode=mode,model=model)
        self.s.atomic(self.path,json.dumps(settings).encode())
        self.mode, self.model, self.accepted = mode, model, True

    def start_download(self,data):
        card=next((item for item in self.cards() if item['name']==data.get('model')),None)
        if (not card or not card['downloadable'] or card['installed'] or data.get('bytes')!=card['bytes']
                or data.get('accepted') is not True or self.active() or self.quitting or self.blocked()
                or (self.download['state']=='paused' and self.download['model']!=card['name'])):
            raise ValueError('请核对模型许可、大小和当前任务。')
        self.cancel=threading.Event()
        def progress(done,total):
            with self.lock:
                self.download=dict(self.download,done=done,total=total)
        def install():
            self.context.authorized=True
            try:
                self.local.install(card['id'],card['bytes'],True,self.cancel,progress)
                result='done'
            except Exception:
                result='failed'
            finally:
                self.context.authorized=False
            with self.lock:
                if result!='done' and self.cancel.is_set():
                    result='cancelled' if self.download['state']=='cancelling' else 'paused'
                try:
                    self.record(result)
                finally:
                    lease.close()
        import msvcrt
        lease=self.task_path.with_suffix('.lock').open('a+b')
        try:
            msvcrt.locking(lease.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            lease.close()
            raise ValueError('另一窗口正在下载模型。')
        self.download=dict(model=card['name'],done=self.local.available(card['id']),total=card['bytes'])
        self.worker=threading.Thread(target=install,daemon=True)
        try:
            self.record('running')
            self.worker.start()
        except Exception:
            lease.close()
            self.download=dict(self.download,state='failed')
            raise

    def online_op(self,op,**fields):
        base = dict(action='onlineReview')
        if op not in ('status','clear','cancel'):
            state=self.online.handle(dict(**base,op='status'))
            base['revision']=state['revision']
            if op not in ('add','select'):
                base['profile']=state['active']
        return self.online.handle(dict(**base,op=op,**fields))

    def configure(self,d):
        with self.lock:
            self.restore()
        op=d.get('op')
        if op=='status':
            return self.status()
        if op in ('cancelDownload','pauseDownload'):
            self.stop_download(op=='cancelDownload')
            return self.status()
        if op=='catalogCancel':
            self.catalog.cancel()
            return {}
        if self.blocked():
            raise ValueError('作答期间不能更改复盘设置。')
        if op=='catalog':
            return self.catalog.refresh(d)
        with self.lock:
            if op=='download':
                self.start_download(d)
                return self.status()
            if op=='clear':
                self.catalog.clear()
                self.preview=None
                self.online_op('clear')
                return self.status()
            if op not in ('finish','save','test'):
                raise ValueError('未知设置。')
            mode=d.get('mode')
            model=d.get('model','')
            if mode=='online':
                if not model or d.get('consent') is not True:
                    raise ValueError('请选择模型并单独同意。')
                url=review_api.endpoint(d.get('baseUrl'))
                selected=d.get('preset')
                if not isinstance(selected,str):
                    raise ValueError('请选择有效的服务商。')
                preset=provider_catalog.PRESETS.get(selected)
                if selected!='custom' and (not preset or url!=preset['baseUrl']):
                    raise ValueError('接口地址与所选服务商不一致。')
                profiles=self.online_op('status')['profiles']
                match=next((p for p in profiles if p['model']==model and p['base_url']==url),None)
                if d.get('key') and d['key'] in str((url,model)):
                    raise ValueError('接口和模型不能包含密钥。')
                if match:
                    self.online_op('select',profile=match['id'])
                else:
                    self.online_op('add',name=f'{model[:30]} · {os.urandom(4).hex()}',base_url=url,model=model)
                if d.get('key'):
                    self.online_op('key',api_key=d['key'])
                self.online_op('consent',agree=True)
                if op=='test':
                    if d.get('confirmed') is not True:
                        raise ValueError('请确认测试。')
                    self.context.test=True
                    try:
                        self.online_op('test',confirmed=True)
                        return dict(ok=True)
                    finally:
                        self.context.test=False
                if op=='save':
                    return self.status()
            elif mode=='local':
                if not any(m['installed'] and m['name']==model for m in self.cards()):
                    raise ValueError('请先下载所选模型。')
            elif mode!='off':
                raise ValueError('请选择复盘方式。')
            if op!='finish':
                raise ValueError('请完成设置。')
            if mode!='online':
                self.catalog.clear()
                self.online_op('clear')
            self.save(mode,model if mode!='off' else '')
            return self.status()

    def review(self,d):
        if self.blocked():
            raise ValueError('作答时不能复盘。')
        op=d.get('op')
        if op=='previewOnline':
            with self.lock:
                state=self.online_op('status')
                preview=self.online.handle(dict(action='onlineReview',op='preview',id=d['id'],at=d['at'],
                                               profile=state['active'],revision=state['revision']))
                self.preview=(d['id'],d['at'],preview['token'],state['active'],state['revision'])
                return review_bridge.preview_card(preview)
        if op=='analyzeOnline':
            if d.get('confirmed') is not True:
                raise ValueError('请确认本次发送。')
            with self.lock:
                saved,self.preview=self.preview,None
                if not saved or saved[:3]!=(d.get('id'),d.get('at'),d.get('previewId')):
                    self.online.invalidate()
                    raise ValueError('预览与本次选择不一致，请重新预览。')
            return self.online.handle(dict(action='onlineReview',op='send',token=saved[2],
                                           profile=saved[3],revision=saved[4],confirmed=True))
        if op=='cancelOnline':
            self.preview=None
            return self.online_op('cancel')
        if op not in ('info','analyze') or not self.s.REVIEW_BUSY.acquire(False):
            raise ValueError('复盘不可用。')
        try:
            with self.s.LOCK:
                raw=self.s.readfile(self.s.HOME/'progress.json',self.s.MAX)
                context,baseline=self.s.wrong_review.from_record(self.s.LIB,json.loads(raw),d['id'],d['at'])
            models=[m['name'] for m in self.cards() if m['installed'] and self.mode=='local' and self.model==m['name']]
            if op=='info':
                return dict(baseline=baseline,models=models,aiConfig=True,
                            onlineAvailable=self.online_op('status')['ready'])
            if d.get('model') not in models:
                raise ValueError('请先选择可用的本机模型。')
            self.context.authorized=True
            result=self.s.ai_review.analyze(self.model,context,bundled=self.local)
            if not result['ok'] or self.blocked():
                raise ValueError('本次本机复盘未完成。')
            return dict(result=result['text'])
        finally:
            self.context.authorized=False
            self.s.REVIEW_BUSY.release()

    def install(self):
        import F47
        regular=self.s.route
        self.exam=F47.install(self.s)
        exam=self.exam
        def regular_route(d):
            action=d['action']
            if action=='updateAcquire':
                return self.s.UPDATES.acquire_package(d,lambda:not self.quitting and not self.blocked() and not self.active())
            if action=='updateExit':
                with self.lock:
                    if self.quitting or self.active() or self.blocked():
                        raise ValueError('当前不能安排安装')
                    return self.s.UPDATES.handle(action,d)
            if action=='studyView':
                if d.get('view') not in ('answer','home','other'):
                    raise ValueError('未知页面。')
                self.answering=d['view']=='answer'
                self.online.invalidate()
                if self.answering:
                    self.stop_download()
                return {}
            if action=='aiConfig':
                return self.configure(d)
            if action=='wrongReview':
                return self.review(d)
            if action in ('updateCheck','updateDownload') and self.blocked():
                return dict(status='disabled')
            if action=='load':
                return regular(d)
            return regular(d)
        def route(d):
            if not isinstance(d,dict):
                raise ValueError('无效请求。')
            action=d['action']
            if action=='quit':
                if self.s.REVIEW_BUSY.locked() or (exam.state and exam.state['status']=='sealed' and exam.worker and exam.worker.is_alive()):
                    raise ValueError('请等待评分或复盘完成。')
                with self.lock:
                    self.skip_install=self.skip_update()
                    result=regular(d)
                    self.quitting=True
                    return result
            if self.quitting:
                raise ValueError('正在退出')
            if action=='desktopSetup':
                return dict(required=not self.accepted, version=self.version,
                            agreementText=AGREEMENT_TEXT if not self.accepted else '')
            if action=='acceptAgreement':
                if not AGREEMENT_TEXT.strip() or not self.version or d.get('version')!=self.version or d.get('accepted') is not True:
                    raise ValueError('需确认已核准的协议。')
                with self.lock:
                    if not self.accepted:
                        self.save('off','')
                return self.status()
            if not self.accepted:
                raise ValueError('请先阅读并接受用户协议。')
            if action=='mock47' and d.get('op')=='start':
                self.online.invalidate()
                self.stop_download()
            return exam.dispatch(regular_route,d)
        self.s.route=route

    def close(self):
        self.stop_download()
        self.catalog.clear()
        self.online.close()
        self.local.close()
