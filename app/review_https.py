"""Private TLS transport for a single user-authorized OpenAI-compatible POST."""
import http.client
import ipaddress
import json
import queue
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit
from provider_catalog import CHAT, PRESETS, filter_models, protocol_for

LIMIT = 192 * 1024
_DNS = threading.BoundedSemaphore(4)
_SPECIAL = tuple(map(ipaddress.ip_network, (
    '168.63.129.16/32','192.0.0.0/24','192.88.99.0/24','198.18.0.0/15','100.64.0.0/10',
    '2001::/23','2001:db8::/32','2002::/16','3fff::/20','2620:4f:8000::/48')))
KEY = re.compile(r'[A-Za-z0-9._~+/=-]{8,512}')


class ReviewError(ValueError):
    """Only constant messages safe to display."""


def endpoint(value):
    bad = ReviewError('请填写 HTTPS 服务基址，不含账号、参数、端口或 /chat/completions。')
    if type(value) is not str or len(value)>300 or not re.fullmatch(
            r'https://[A-Za-z0-9.-]+(?:/[a-zA-Z0-9_~.-]+)*/?',value):
        raise bad
    url=urlsplit(value)
    host=url.hostname
    labels=host.split('.')
    path=url.path.rstrip('/')
    if (len(host)>253 or len(labels)<2 or
        not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',x) for x in labels)
        or not re.fullmatch('[a-z]{2,63}',labels[-1])
        or labels[-1] in ('local','localhost','internal','invalid','test','example','onion','arpa','lan','home')
        or any(x.startswith('xn--') for x in labels)
        or any(x in ('.','..') for x in path.split('/'))
        or path.lower().endswith(('/chat/completions','/messages','/responses'))):
        raise bad
    return 'https://'+host+path


def _public(text):
    ip=ipaddress.ip_address(text)
    return (ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback
            or ip.is_link_local or ip.is_unspecified or ip.is_private)
            and (ip.version==4 or ip in ipaddress.ip_network('2000::/3'))
            and not any(ip in net for net in _SPECIAL))


def _resolve(host):
    if not _DNS.acquire(False):
        raise TimeoutError()
    answers=queue.Queue(1)
    def lookup():
        try:
            rows=socket.getaddrinfo(host+'.',443,type=socket.SOCK_STREAM,proto=socket.IPPROTO_TCP)
        except Exception:
            rows=[]
        finally:
            _DNS.release()
        answers.put(rows)
    threading.Thread(target=lookup,daemon=True).start()
    rows=answers.get(timeout=5)
    valid=[]
    for family,_,_,_,addr in rows:
        if (family not in (socket.AF_INET,socket.AF_INET6) or addr[1]!=443
            or '%' in addr[0] or (family==socket.AF_INET6 and addr[3]) or not _public(addr[0])):
            raise ReviewError('服务地址必须仅解析到公网地址。')
        numeric=socket.inet_ntop(family,socket.inet_pton(family,addr[0]))
        valid.append((family,(numeric,443)))
    if not valid:
        raise ReviewError('无法解析服务商域名。')
    return min(valid,key=lambda x:x[0]!=socket.AF_INET)


def _context():
    # Avoid optional SSLKEYLOGFILE behavior of create_default_context.
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    ctx.load_default_certs(ssl.Purpose.SERVER_AUTH)
    return ctx


def _read_json(sock):
    with http.client.HTTPResponse(sock) as reply:
        reply.begin()
        if reply.status in (401,403):
            raise ReviewError('认证失败，请核对当前配置的密钥和权限。')
        if reply.status==429:
            raise ReviewError('服务商限流或额度不足。')
        if reply.status!=200:
            raise ReviewError('服务商未成功响应，请检查地址和模型 ID。不会自动跳转或重试。')
        if (reply.headers.get_content_type()!='application/json'
                or reply.getheader('Content-Encoding','identity').lower()!='identity'
                or (reply.length is not None and reply.length>LIMIT)):
            raise ReviewError('服务响应格式或大小不符合要求。')
        data=reply.read(LIMIT+1)
        if len(data)>LIMIT:
            raise ReviewError('服务响应过大。')
        return json.loads(data.decode('utf-8'))


def _text(data,protocol):
    if protocol=='chat':
        choice=data['choices'][0]
        msg=choice['message']
        if (msg.get('tool_calls') or msg.get('function_call')
                or choice.get('finish_reason') not in ('stop','length')
                or msg.get('role')!='assistant' or type(msg.get('content')) is not str):
            raise ReviewError('未收到纯文本回复。')
        result=msg['content']
    elif protocol=='claude':
        blocks=data.get('content')
        if (data.get('type')!='message' or data.get('role')!='assistant' or
            data.get('stop_reason') not in ('end_turn','max_tokens','stop_sequence') or
            not isinstance(blocks,list) or any(b.get('type')!='text' for b in blocks)):
            raise ReviewError('未收到纯文本回复。')
        result='\n'.join(b['text'] for b in blocks)
    else:
        chunks=[]
        if data.get('status')!='completed':
            raise ReviewError('服务商没有返回完整的文本回复。')
        for item in data['output']:
            if item.get('type')=='reasoning':
                continue
            if item.get('type')!='message' or item.get('role')!='assistant':
                raise ReviewError('未收到纯文本回复。')
            for b in item['content']:
                if b.get('type')!='output_text':
                    raise ReviewError('未收到纯文本回复。')
                chunks.append(b['text'])
        result='\n'.join(chunks)
    text=re.sub(r'[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]','',result).strip()
    text.encode('utf-8')
    if not text:
        raise ReviewError('未收到复盘内容。')
    return text


def _read(sock):
    return _text(_read_json(sock),'chat')


def _stop(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _request(base,key,payload,guard,protocol,suffix,parse):
    method='GET' if payload is None else 'POST'
    if protocol=='claude':
        auth=f'x-api-key: {key}\r\nanthropic-version: 2026-10-21\r\n'
    elif protocol=='gemini-catalog':
        auth=f'x-goog-api-key: {key}\r\n'
    else:
        auth=f'Authorization: Bearer {key}\r\n' 
    try:
        url=urlsplit(endpoint(base))
        host=url.hostname
        if not KEY.fullmatch(key):
            raise ReviewError('密钥格式不符。')
        deadline=time.monotonic()+(12 if method=='GET' else 40)
        body=b'' if payload is None else payload.encode('utf-8')
        if len(body)>65536:
            raise ReviewError('本题内容过长。')
        guard(lambda:None)
        family,address=_resolve(host)
        ctx=_context()
        with socket.socket(family,socket.SOCK_STREAM) as raw:
            raw.settimeout(7)
            guard(lambda:None)
            raw.connect(address)
            if raw.getpeername()[:2]!=address:
                raise ReviewError('对端校验失败。')
            guard(lambda:None)
            with ctx.wrap_socket(raw,server_hostname=host) as tls:
                remain=deadline-time.monotonic()
                if remain<=0:
                    raise TimeoutError()
                timer=threading.Timer(remain,_stop,args=(tls,))
                timer.daemon=True
                timer.start()
                try:
                    header=(f'{method} {url.path}{suffix} HTTP/1.1\r\nHost: {host}\r\n'
                            f'Content-Type: application/json\r\nAccept: application/json\r\n'
                            f'{auth}Content-Length: {len(body)}\r\n'
                            'Connection: close\r\n\r\n')
                    tls.settimeout(4)
                    guard(lambda:tls.sendall(header.encode('ascii')+body))
                    tls.settimeout(max(.1,deadline-time.monotonic()))
                    result=_read(tls) if parse is None else parse(_read_json(tls))
                    if time.monotonic()>=deadline:
                        raise TimeoutError()
                    if isinstance(result,str) and key in result:
                        raise ReviewError('响应包含敏感信息，已拦截。')
                    return result
                finally:
                    timer.cancel()
    except ReviewError:
        raise
    except ssl.SSLError:
        reason='HTTPS 证书或连接校验失败。'
    except (TimeoutError,queue.Empty):
        reason='请求超时，未自动重试。'
    except Exception:
        reason='连接失败或响应无效，请检查服务商配置。'
    raise ReviewError(reason)



def post(base,key,payload,guard):
    protocol=protocol_for(base)
    return _request(base,key,payload,guard,protocol,CHAT[protocol],None if protocol=='chat' else lambda data:_text(data,protocol))


def discover(preset,key,guard):
    p=PRESETS.get(preset)
    if not p or not p['modelsPath']:
        raise ReviewError('此服务商未启用官方型号列表查询。')
    if preset=='gemini':
        def parse(data):
            rows=[]
            for item in data['models'][:3000]:
                name=item.get('name','')
                if name.startswith('models/') and 'generateContent' in item.get('supportedGenerationMethods',[]):
                    rows.append({'id':name.removeprefix('models/')})
            return filter_models(p,{'data':rows},key)
        return _request('https://generativelanguage.googleapis.com/v1beta',key,None,
                        guard,'gemini-catalog','/models',parse)
    return _request(p['baseUrl'],key,None,guard,p['protocol'],p['modelsPath'],
                    lambda data:filter_models(p,data,key))
