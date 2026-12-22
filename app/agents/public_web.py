"""Hosted mode uses visitor credentials only. Never open the local profile store."""
import os
from flask import request, jsonify, g
from . import model_providers as mp, model_api

def hosted():
    return os.getenv('EVENTLENS_PUBLIC')=='1' or request.host.split(':')[0] not in ('localhost','127.0.0.1') or request.remote_addr not in ('127.0.0.1','::1')

def credential(item):
    if not isinstance(item,dict): raise ValueError()
    uid=item.get('engine')
    spec=mp.CATALOG.get(uid)
    key=item.get('key','')
    if not spec or not spec.base_url or not isinstance(key,str) or not 6<=len(key.strip())<=1024 or item.get('base_url')!=spec.base_url:
        raise ValueError('请填写个人密钥，并使用服务商默认地址。')
    cfg=mp.validate_provider(uid,item.get('model',''),spec.base_url)
    return model_api.Model(uid,spec.name,cfg['model'],mp._credential(uid,key,spec.base_url),spec.base_url+'/chat/completions',True)

def install(server):
    @server.before_request
    def protect():
        if not hosted() or not request.path.startswith('/api/'):return
        path=request.path
        if path=='/api/agent/models' and request.method=='GET':
            return jsonify(providers=[dict(id=k,name=v.name,base_url=v.base_url,model=v.model,configured=False,env='') for k,v in mp.CATALOG.items() if v.base_url],profiles=[],encryption=False,qoder=dict(configured=False))
        if path.startswith('/api/agent/models') or path in ('/api/note','/api/model-test'):
            return jsonify(error='公网不共享本机模型配置，请使用个人密钥。'),403
        if path not in ('/api/chat','/api/agent','/api/agent/stream'):return
        if request.headers.get('Origin') not in {'https://eventlens.site','https://www.eventlens.site'} or request.headers.get('Sec-Fetch-Site','same-origin')!='same-origin' or not request.is_json:
            return jsonify(error='请通过 https://eventlens.site 同源访问。'),403
        if not request.content_length or request.content_length>7*1024**2:return jsonify(error='请求长度不符合要求'),413
        data=request.get_json(silent=True)
        try:
            if not isinstance(data,dict) or 'profile_id' in data or data.get('model') is True:raise ValueError()
            if path=='/api/chat':
                configs=data.get('models',{})
                if not isinstance(configs,dict) or not configs.keys()<=model_api.AGENTS:raise ValueError()
                g.visitor_models={k:credential(v) for k,v in configs.items()}
                if data.get('test') is True:
                    from .engines import check_connection
                    v=configs['lead']
                    check_connection(v['engine'],v['key'],v['model'],v['base_url'])
                    return jsonify(ok=True,message='连接成功，已收到模型回复。')
            elif data.get('engine','rules')!='rules':
                credential(data)
            g.visitor_ok=True
        except (ValueError,KeyError,TypeError,AttributeError):
            return jsonify(error='请核对模型名称、默认地址和个人密钥。公网不支持本机配置。'),400
