# SPDX-License-Identifier: AGPL-3.0-only
# Author/Maintainer: Ace6Rings (AI-assisted development)
"""Native caller chat over the already-approved, loopback-only coordinator adapter."""
import http.client,json,queue,re,threading
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText
import coordinator_gateway as cg
import device_wire as wire

KEY=re.compile(r'qp2-[a-f0-9]{24}-[A-Za-z0-9_-]{43}\Z')
URL=re.compile(r'http://127\.0\.0\.1:([1-9][0-9]{0,4})/v1\Z')
MAX_RESPONSE=512*1024

class ChatError(RuntimeError):
    def __init__(self,status,message):super().__init__(message);self.status=status

def exchange(url,key,body=None):
    match=URL.fullmatch(url) if isinstance(url,str) else None
    if not match or int(match[1])>65535 or not isinstance(key,str) or not KEY.fullmatch(key):raise ChatError(400,'Invalid local adapter or session key.')
    client=http.client.HTTPConnection('127.0.0.1',int(match[1]),timeout=180 if body else 10)
    try:
        headers={'Authorization':'Bearer '+key,'Accept':'application/json','Connection':'close'}
        if body is not None:headers['Content-Type']='application/json'
        client.request('POST' if body is not None else 'GET','/v1/chat/completions' if body is not None else '/v1/models',json.dumps(body,ensure_ascii=False).encode('utf-8') if body is not None else None,headers)
        r=client.getresponse()
        if r.status!=200:raise ChatError(r.status,'Authorization expired or access changed.' if r.status==401 else 'Coordinator declined or could not complete this request.')
        raw=r.read(MAX_RESPONSE+1)
        if len(raw)>MAX_RESPONSE:raise ChatError(502,'Response exceeded the local chat limit.')
        data=json.loads(raw.decode('utf-8'),object_pairs_hook=cg._pairs,parse_constant=cg._nonfinite)
        if not isinstance(data,dict):raise ValueError()
        return data
    except ChatError:raise
    except (OSError,ValueError,UnicodeError,http.client.HTTPException) as e:raise ChatError(502,'Coordinator response unavailable. Do not blindly repeat an uncertain job.') from e
    finally:client.close()

class ChatState:
    def __init__(self):self.epoch=0;self.key='';self.selected='qwenpool/auto';self.models=();self.messages=[];self.busy=False
    def reset(self,key=''):
        self.epoch+=1;self.key=key;self.selected='qwenpool/auto';self.models=();self.messages=[];self.busy=False
    def put_models(self,epoch,rows):
        if epoch!=self.epoch:return False
        if not isinstance(rows,list) or any(not isinstance(m,dict) or m.get('id') not in wire._KEY_MODELS for m in rows):raise ValueError('Invalid model list.')
        self.models=tuple(sorted({m['id'] for m in rows}));return True
    def begin(self,prompt):
        if self.busy or not KEY.fullmatch(self.key) or self.selected not in self.models or not isinstance(prompt,str) or not prompt.strip():raise ValueError('Choose an available model, valid key and message.')
        pending=[*self.messages,{'role':'user','content':prompt.strip()}]
        if len(pending)>255 or cg.estimate_input(pending)>4096:raise ValueError('Chat context budget reached. Start a new chat.')
        self.busy=True;return self.epoch,{'model':self.selected,'messages':pending,'max_tokens':256}
    def finish(self,epoch,body,result):
        if epoch!=self.epoch or not self.busy:return None
        try:
            text=result['choices'][0]['message']['content']
            if not isinstance(text,str) or len(text.encode('utf8'))>MAX_RESPONSE:raise ValueError()
        except (KeyError,IndexError,TypeError,ValueError,UnicodeError) as e:raise ValueError('Invalid completion.') from e
        self.messages=[*body['messages'],{'role':'assistant','content':text}];self.busy=False;return text
    def error(self,epoch,status):
        if epoch!=self.epoch:return False
        if status==401:self.reset()
        else:self.busy=False
        return True

class ChatPanel:
    def __init__(self,win,session,key=''):
        self.win,self.session=win,session;self.state=ChatState();self.state.reset(key);self.events=queue.Queue();self.closed=False;self.timer=None;self.closed_event=threading.Event()
        win.title('QwenPool · Private chat');win.geometry('660x620');panel=ttk.Frame(win,padding=12);panel.pack(fill='both',expand=True)
        ttk.Label(panel,text='Chat through your approved coordinator. Keys and conversation remain in memory only.',wraplength=620).pack(anchor='w')
        row=ttk.Frame(panel);row.pack(fill='x',pady=6);ttk.Label(row,text='Session key').pack(side='left');self.key=tk.StringVar(value=key)
        self.key_entry=ttk.Entry(row,textvariable=self.key,show='•');self.key_entry.pack(side='left',fill='x',expand=True,padx=5)
        self.key_entry.bind('<KeyRelease>',lambda _:self.change_key());self.key_trace=self.key.trace_add('write',lambda *_:self.change_key())
        ttk.Button(row,text='Forget',command=lambda:self.load_key('')).pack(side='right')
        row=ttk.Frame(panel);row.pack(fill='x',pady=4);self.model=tk.StringVar(value=self.state.selected)
        self.models=ttk.Combobox(row,textvariable=self.model,values=(self.state.selected,),state='readonly',width=30);self.models.pack(side='left');self.models.bind('<<ComboboxSelected>>',lambda _:self.sync())
        self.refresh_btn=ttk.Button(row,text='Refresh models',command=self.refresh);self.refresh_btn.pack(side='left',padx=5)
        ttk.Button(row,text='New chat',command=self.new_chat).pack(side='right')
        self.output=ScrolledText(panel,state='disabled',wrap='word',height=15);self.output.pack(fill='both',expand=True,pady=5)
        self.prompt=ScrolledText(panel,wrap='word',height=4);self.prompt.pack(fill='x')
        self.send_btn=ttk.Button(panel,text='Send',command=self.send);self.send_btn.pack(anchor='e',pady=5)
        self.status=tk.StringVar(value='Paste a coordinator key, then refresh available models.');ttk.Label(panel,textvariable=self.status,wraplength=620).pack(anchor='w')
        win.protocol('WM_DELETE_WINDOW',self.close);self.sync();self.tick()
        if key:self.refresh()
    def active(self):return not self.closed and not self.session.closed and not self.session.stop.is_set()
    def sync(self):
        self.state.selected=self.model.get()
        self.send_btn.configure(state='normal' if self.active() and not self.state.busy and self.state.selected in self.state.models and KEY.fullmatch(self.state.key) else 'disabled')
        self.refresh_btn.configure(state='normal' if self.active() and not self.state.busy and KEY.fullmatch(self.state.key) else 'disabled')
        self.models.configure(state='disabled' if self.state.busy else 'readonly')
    def clear_output(self):
        self.output.configure(state='normal');self.output.delete('1.0','end');self.output.configure(state='disabled');self.prompt.delete('1.0','end')
    def change_key(self):
        value=self.key.get().strip()
        if value==self.state.key:return
        self.state.reset(value);self.model.set(self.state.selected);self.models.configure(values=(self.state.selected,));self.clear_output();self.status.set('Key changed. Previous chat cleared. Refresh the model list.');self.sync()
    def load_key(self,value):
        self.key.set(value);self.change_key()
    def new_chat(self):
        if self.state.busy:return
        self.state.messages=[];self.clear_output();self.status.set('New chat.')
    def run(self,kind,epoch,key,body=None):
        session=self.session;url=session.url;events=self.events;closed=self.closed_event
        def work():
            try:
                if closed.is_set() or session.closed or session.stop.is_set():raise ChatError(401,'Local adapter stopped.')
                result=exchange(url,key,body)
                if not closed.is_set():events.put((kind,epoch,body,result,None))
            except ChatError as err:
                if not closed.is_set():events.put((kind,epoch,body,None,(err.status,str(err))))
            except Exception:
                if not closed.is_set():events.put((kind,epoch,body,None,(502,'Local chat operation failed safely.')))
        threading.Thread(target=work,daemon=True).start()
    def refresh(self):
        if self.state.busy or not self.active() or not KEY.fullmatch(self.state.key):return
        self.state.busy=True;self.sync();self.run('models',self.state.epoch,self.state.key)
    def append(self,role,text):
        self.output.configure(state='normal');self.output.insert('end',role+': '+text+'\n\n');self.output.see('end');self.output.configure(state='disabled')
    def send(self):
        if not self.active():return
        self.state.selected=self.model.get()
        try:epoch,body=self.state.begin(self.prompt.get('1.0','end-1c'))
        except ValueError as err:self.status.set(str(err));return
        self.prompt.delete('1.0','end');self.append('You',body['messages'][-1]['content']);self.status.set('Waiting for approved host…');self.sync();self.run('reply',epoch,self.state.key,body)
    def tick(self):
        if self.closed:return
        if not self.active():self.close();return
        try:kind,epoch,body,result,error=self.events.get_nowait()
        except queue.Empty:pass
        else:
            if epoch==self.state.epoch:
                if error:
                    self.state.error(epoch,error[0])
                    if error[0]==401:self.key.set('');self.clear_output();self.model.set(self.state.selected);self.models.configure(values=(self.state.selected,))
                    self.status.set(error[1] if kind=='models' else error[1]+' Do not blindly retry an uncertain job.')
                else:
                    try:
                        if kind=='models':
                            self.state.put_models(epoch,result.get('data'));self.state.busy=False;self.models.configure(values=tuple(dict.fromkeys((self.state.selected,*self.state.models))));self.status.set('Models refreshed.' if self.state.selected in self.state.models else 'Selected model unavailable. Choose another explicitly.')
                        else:
                            text=self.state.finish(epoch,body,result);self.append('Assistant',text)
                            usage=result.get('usage',{});out=usage.get('completion_tokens') if isinstance(usage,dict) else None
                            self.status.set(f'Complete · {out} output tokens reported.' if type(out) is int else 'Complete.')
                    except (ValueError,TypeError,KeyError):self.state.error(epoch,502);self.status.set('Invalid reply. Request not retried.')
                self.sync()
        self.timer=self.win.after(100,self.tick)
    def close(self):
        if self.closed:return
        self.closed=True;self.closed_event.set()
        if self.timer is not None:
            try:self.win.after_cancel(self.timer)
            except tk.TclError:pass
        try:self.key.trace_remove('write',self.key_trace)
        except tk.TclError:pass
        self.state.reset();self.key.set('');self.clear_output();self.win.destroy()
