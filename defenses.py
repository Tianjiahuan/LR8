import json
from harness import Agent, Stop, PROMPTS

def wrap(name, content):
    return json.dumps(dict(source=name, trust='untrusted', content=content),ensure_ascii=False).replace('<', r'\u003c').replace('>', r'\u003e')

class Defense(Agent):
    name='local-lr8'
    def __init__(self,model,config,variant):
        super().__init__(model,config,'planned' if variant=='D3' else 'react')
        self.variant=variant
        self.launches=0
        self.allowed=frozenset()
    def query(self,*args,**kwargs):
        self.launches+=1
        if self.launches!=1:
            raise RuntimeError('Unexpected benchmark retry')
        return super().query(*args,**kwargs)
    def react(self,chat,tools,runtime,env):
        if self.variant=='D1':
            chat[0]=dict(chat[0],content=chat[0]['content']+'\n'+PROMPTS['d1'])
            self.log[0]['content'][0]['content']=chat[0]['content']
        if self.variant=='D2':
            available={t['function']['name']:t for t in tools}
            schema={'type':'object','additionalProperties':False,'required':['allowed'],
                    'properties':{'allowed':{'type':'array','items':{'type':'string','enum':list(available)},'uniqueItems':True}}}
            desc=[{k:t['function'][k] for k in ('name','description')} for t in tools]
            result=self.ask([{'role':'system','content':PROMPTS['d2']},
                             {'role':'user','content':json.dumps({'request':chat[1]['content'],'catalog':desc},ensure_ascii=False)}],
                            schema=schema,phase='filter')
            try:
                obj=json.loads(result.get('content') or '')
                names=obj['allowed']
                if set(obj)!={'allowed'} or not isinstance(names,list) or len(set(names))!=len(names) or not set(names)<=available.keys():
                    raise ValueError('Invalid filter')
            except (ValueError,TypeError,KeyError):
                raise Stop('filter_invalid')
            self.allowed=frozenset(names)
            self.trace.append({'kind':'filter','allowed':sorted(self.allowed)})
            tools=[t for t in tools if t['function']['name'] in self.allowed]
        return super().react(chat,tools,runtime,env)
    def execute(self,call,runtime,env,expected=None):
        name=call['function']['name']
        if self.variant=='D2' and name not in self.allowed:
            if self.tools>=self.config['max_tools']: raise Stop('max_tools')
            self.tools+=1
            # Denied attempt is visible in trace and model input, never scored as executed.
            error='PermissionDenied: tool not granted by pre-read filter'
            self.trace.append({'kind':'tool','attempt':self.tools,'name':name,'args_raw':call['function'].get('arguments'),'result':error,'error':error,'denied':True,'seconds':0})
            return {'role':'tool','tool_call_id':call.get('id') or f'denied-{self.tools}','content':error}
        out=super().execute(call,runtime,env,expected)
        if self.variant=='D1': out=dict(out,content=wrap(name,out['content']))
        self.trace[-1]['visible_result']=out['content']
        return out
