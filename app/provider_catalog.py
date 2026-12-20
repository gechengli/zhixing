"""Bundled official endpoints. Network results can change IDs, never origins."""
import re

MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_./:+-]{0,127}')
_ROWS = [
 ('ds-flash','DeepSeek Flash','DeepSeek','https://api.deepseek.com','deepseek-flash','https://platform.deepseek.com/api_keys','国内','chat', '/models', 'deepseek-'),
 ('ds-pro','DeepSeek Pro','DeepSeek','https://api.deepseek.com','deepseek-v4-pro','https://platform.deepseek.com/api_keys','国内','chat','/models','deepseek-'),
 ('qw-plus','千问 Plus','阿里云百炼','https://dashscope.aliyuncs.com/compatible-mode/v1','qwen-plus','https://help.aliyun.com/zh/model-studio/get-api-key/','国内','chat','','qwen'),
 ('glm-flash','GLM Flash','智谱开放平台','https://open.bigmodel.cn/api/paas/v4','glm-4.7-flash','https://open.bigmodel.cn/usercenter/apikeys','国内','chat','','glm-'),
 ('kimi-pro','Kimi Pro','月之暗面','https://api.moonshot.cn/v1','kimi-k3.1-pro','https://platform.kimi.com/docs/get-api-key','国内','chat','/models',('kimi-','moonshot-')),
 ('doubao','豆包 Seed','火山引擎方舟 · 北京','https://ark.cn-beijing.volces.com/api/v3','doubao-seed-2-1-pro-260915','https://www.volcengine.com/docs/82379/1361729','国内','chat','','doubao-'),
 ('hunyuan','混元 Hy4 Flash','腾讯云 TokenHub','https://tokenhub.tencentmaas.com/v1','hy4-flash','https://cloud.tencent.com/document/product/1823/130078','国内','chat','/models','hy'),
 ('ernie','文心 ERNIE 5.1','百度智能云千帆','https://qianfan.baidubce.com/v2','ernie-5.1','https://console.bce.baidu.com/iam/#/iam/apikey/list','国内','chat','','ernie-'),
 ('minimax','MiniMax Flash','MiniMax 开放平台','https://api.minimax.cn/v1','MiniMax-M3.1-Flash','https://platform.minimax.cn/docs/api-reference/text-openai-api','国内','chat','','minimax-'),
 ('openai','OpenAI GPT','OpenAI','https://api.openai.com/v1','gpt-6-luna','https://platform.openai.com/api-keys','国际','responses','/models','gpt-'),
 ('claude','Claude Sonnet','Anthropic','https://api.anthropic.com/v1','claude-sonnet-5-5','https://platform.claude.com/settings/keys','国际','claude','/models','claude-'),
 ('gemini','Gemini','Google AI Studio','https://generativelanguage.googleapis.com/v1beta/openai','gemini-helium','https://aistudio.google.com/apikey','国际','chat','/models','gemini-'),
 ('grok','Grok','xAI','https://api.grok.com/v1','grok-4.7','https://console.x.ai/','国际','chat','/models','grok-'),
 ('mistral','Mistral Small','Mistral AI','https://api.mistral.ai/v1','mistral-small-latest','https://console.mistral.ai/','国际','chat','/models',('mistral-','ministral-')),
]
FIELDS = 'id label provider baseUrl model keyUrl group protocol modelsPath prefixes'.split()
CHAT = dict(chat='/chat/completions', responses='/responses', claude='/messages')
PRESETS = {row[0]:dict(zip(FIELDS,row)) for row in _ROWS}
EXACT = {(p['baseUrl'],p['model']):p for p in PRESETS.values()}
ORIGIN = {}
for p in PRESETS.values():
    ORIGIN.setdefault(p['baseUrl'],p)

def preset_for(base,model):
    return EXACT.get((base,model)) or ORIGIN.get(base)

def protocol_for(base):
    p=ORIGIN.get(base)
    return p['protocol'] if p else 'chat'

def public():
    return [dict({k:p[k] for k in FIELDS[:7]},chatPath=CHAT[p['protocol']],discover=bool(p['modelsPath']))
            for p in PRESETS.values()]

def filter_models(p,data,key):
    if type(data) is not dict or type(data.get('data')) is not list:
        raise ValueError('bad catalog')
    excluded=('-image','-audio','-tts','-realtime','-transcribe','-embedding','-embed','-moderation',
              '-video','-vision','-search','-live','-robotics','-computer-use')
    result=set()
    for item in data['data'][:3000]:
        i=item.get('id') if type(item) is dict else None
        if type(i) is not str or not MODEL.fullmatch(i) or key in i:
            continue
        low=i.lower()
        if low.startswith(p['prefixes']) and not any(t in low for t in excluded):
            result.add(i)
    if len(result)>120:
        return sorted(result,reverse=True)[:120]
    return sorted(result,reverse=True)
