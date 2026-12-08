#!/usr/bin/env python3
"""Disposable CI capability diagnostic. Never a popup/product acceptance gate."""
import argparse
import base64
import hashlib
import http.server
import http.client
import urllib.parse
import json
import os
import pathlib
import queue
import secrets
import select
import subprocess
import sys
import tempfile
import threading
import time

import psutil

MAX_FRAME = 4 * 1024 * 1024


def require(value, code):
    if not value:
        raise AssertionError(code)


class Frames:
    def __init__(self):
        self.buffer = bytearray()

    def feed(self, chunk):
        self.buffer.extend(chunk)
        result = []
        while b'\0' in self.buffer:
            index = self.buffer.index(0)
            require(0 < index <= MAX_FRAME, 'pipe_frame_bound')
            raw = bytes(self.buffer[:index])
            del self.buffer[:index + 1]
            item = json.loads(raw)
            require(isinstance(item, dict), 'pipe_frame_schema')
            result.append(item)
        require(len(self.buffer) <= MAX_FRAME, 'pipe_frame_bound')
        return result


def spawn_pipe(args, env):
    """Only the child receives FD3/4; no parent dup2/global FD mutations."""
    child_read, parent_write = os.pipe()
    parent_read, child_write = os.pipe()
    sources = []
    try:
        kwargs = dict(env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, close_fds=True)
        if sys.platform == 'win32':
            import msvcrt
            read_handle, write_handle = [msvcrt.get_osfhandle(fd) for fd in (child_read, child_write)]
            for handle in (read_handle, write_handle):
                os.set_handle_inheritable(handle, True)
            startup = subprocess.STARTUPINFO()
            startup.lpAttributeList = {'handle_list': [read_handle, write_handle]}
            kwargs['startupinfo'] = startup
            args = [*args, '--remote-debugging-io-pipes=' + str(read_handle & 0xffffffff) + ',' + str(write_handle & 0xffffffff)]
        else:
            import fcntl
            sources = [fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10) for fd in (child_read, child_write)]
            read_source, write_source = sources
            # Two fresh pipes ensure both low slots exist, whether owned by
            # this helper or pre-existing in the parent. They are overwritten
            # ONLY in the child, then kept across Popen's close_fds pass.
            os.fstat(3); os.fstat(4)
            def remap():
                os.dup2(read_source, 3, inheritable=True)
                os.dup2(write_source, 4, inheritable=True)
                os.close(read_source); os.close(write_source)
            kwargs.update(pass_fds=(3, 4, *sources), preexec_fn=remap, start_new_session=True)
        process = subprocess.Popen(args, **kwargs)
        return process, parent_read, parent_write
    except BaseException:
        os.close(parent_read); os.close(parent_write)
        raise
    finally:
        for fd in (child_read, child_write, *sources):
            os.close(fd)


class Pipe:
    def __init__(self, read_fd, write_fd):
        self.read_fd, self.write_fd = read_fd, write_fd
        self.messages = queue.Queue(maxsize=256)
        self.next_id = 1
        self.failure = None
        self.pending = {}
        self.events = []
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        frames = Frames()
        try:
            while True:
                chunk = os.read(self.read_fd, 65536)
                if not chunk:
                    raise EOFError()
                for item in frames.feed(chunk):
                    self.messages.put_nowait(item)
        except BaseException as error:
            self.failure = type(error).__name__

    def submit(self, method, params=None, session=None):
        require(len(self.pending)<128,'pipe_pending_bound')
        identifier=self.next_id;self.next_id+=1
        packet={'id':identifier,'method':method,'params':params or {}}
        if session is not None:packet['sessionId']=session
        wire=json.dumps(packet,separators=(',',':')).encode()+b'\0'
        require(len(wire)<=MAX_FRAME,'pipe_request_bound')
        self.pending[identifier]={'session':session,'response':None}
        view=memoryview(wire)
        while view:
            count=os.write(self.write_fd,view);require(count>0,'pipe_write_failed');view=view[count:]
        return identifier

    def pump(self, timeout=.05):
        try:item=self.messages.get(timeout=timeout)
        except queue.Empty:
            require(self.failure is None,'pipe_reader_failed');return
        if 'id' in item:
            entry=self.pending.get(item['id']);require(entry is not None,'pipe_unexpected_response')
            require(item.get('sessionId')==entry['session'],'pipe_response_session_mismatch')
            require(entry['response'] is None,'pipe_duplicate_response');entry['response']=item
        else:
            require(len(self.events)<256,'pipe_event_bound');self.events.append(item)

    def take_events(self):
        events=self.events;self.events=[];return events

    def wait(self, identifier, timeout=4):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            entry=self.pending[identifier]
            if entry['response'] is not None:
                item=self.pending.pop(identifier)['response']
                require('error' not in item and isinstance(item.get('result'),dict),'pipe_rpc_rejected')
                return item['result']
            self.pump()
        raise AssertionError('pipe_rpc_timeout')

    def call(self, method, params=None, timeout=18, session=None):
        return self.wait(self.submit(method,params,session),timeout)

    def close(self):
        for fd in (self.write_fd, self.read_fd):
            try: os.close(fd)
            except OSError: pass
        self.thread.join(timeout=2)


def owned_tree(process, identities):
    try:
        root = psutil.Process(process.pid)
        identities.update((p.pid, p.create_time()) for p in [root] + root.children(recursive=True))
    except psutil.NoSuchProcess:
        pass
    result = []
    for pid, born in list(identities):
        try:
            p = psutil.Process(pid)
            if p.create_time() == born and p.is_running(): result.append(p)
        except psutil.NoSuchProcess: pass
    return result


def listen_sample(process, identities):
    result = set()
    for p in owned_tree(process, identities):
        try:
            for c in p.net_connections(kind='tcp'):
                if c.status == psutil.CONN_LISTEN:
                    result.add((p.pid, c.laddr.port))
        except psutil.NoSuchProcess: pass
    return result


def self_test():
    frames = Frames()
    require(frames.feed(b'{"id":1,"res') == [], 'fragment_test')
    require(frames.feed(b'ult":{}}\0{"method":"event"}\0') == [{'id': 1, 'result': {}}, {'method': 'event'}], 'framing_test')
    for raw in (b'\0', b'[]\0', b' ' * (MAX_FRAME + 1)):
        try: Frames().feed(raw)
        except (AssertionError, ValueError): pass
        else: raise AssertionError('invalid_frame_accepted')
    if sys.platform != 'win32':
        before = {fd: os.fstat(fd) for fd in (3, 4) if _valid_fd(fd)}
        code = 'import os,json; b=b""\nwhile b"\\0" not in b: b+=os.read(3,4096)\nx=json.loads(b[:-1]);os.write(4,json.dumps({"id":x["id"],"result":{"owned_pipe":True}}).encode()+b"\\0")'
        p, r, w = spawn_pipe([sys.executable, '-c', code], dict(os.environ))
        pipe = Pipe(r, w)
        try:
            require(pipe.call('SyntheticTransport.selfTest', timeout=4) == {'owned_pipe': True}, 'child_fd_mapping')
            p.stdin.close(); require(p.wait(timeout=4) == 0, 'selftest_child_exit')
        finally:
            pipe.close()
            if p.poll() is None: p.kill(); p.wait()
        for fd, stat in before.items():
            current = os.fstat(fd)
            require((stat.st_dev, stat.st_ino) == (current.st_dev, current.st_ino), 'parent_fd_changed')
    mux=object.__new__(Pipe);mux.messages=queue.Queue();mux.failure=None;mux.events=[]
    mux.pending={1:{'session':None,'response':None},2:{'session':'owned-child','response':None}}
    mux.messages.put({'method':'Target.attachedToTarget','params':{'waitingForDebugger':True}})
    mux.messages.put({'id':2,'sessionId':'owned-child','result':{'second':True}})
    mux.messages.put({'id':1,'result':{'first':True}})
    require(mux.wait(1,1)=={'first':True},'mux_first_response')
    require(mux.wait(2,1)=={'second':True},'mux_retained_other_response')
    require(len(mux.take_events())==1,'mux_retained_attach_event')
    class FakePipe:
        def __init__(self):self.pending={};self.events=[];self.sent=[];self.next_id=0
        def submit(self,method,params,session):
            self.next_id+=1;self.sent.append((method,session));self.pending[self.next_id]={'response':None};return self.next_id
        def take_events(self):result=self.events;self.events=[];return result
        def ack(self):
            for entry in self.pending.values():entry['response']={'result':{}}
    fake=FakePipe();facts=dict(tab_attached=0,page_attached=0,unknown_root_count=0,opener_bound_pages=0)
    hs=PopupAttachHandshake(fake,'anchor','Asia/Almaty',facts)
    def attached(kind,target,session,parent=None,waiting=False,opener=None):
        info={'type':kind,'targetId':target}
        if opener:info['openerId']=opener
        event={'method':'Target.attachedToTarget','params':{'targetInfo':info,'sessionId':session,'waitingForDebugger':waiting}}
        if parent:event['sessionId']=parent
        fake.events.append(event)
    # The fixture's second ordinary root is not the requested popup.
    attached('tab','root2','t2');attached('page','root2','p2','t2')
    hs.tick();fake.ack();hs.tick()
    require(hs.popup is None and facts['unknown_root_count']==1,'fixture_root2_misclassified')
    attached('tab','popup3','t3',waiting=True)
    hs.tick();fake.ack();hs.tick()
    require(('Runtime.runIfWaitingForDebugger','t3') not in fake.sent,'tab_released_before_page')
    attached('page','popup3','p3','t3',opener='anchor')
    hs.tick()
    require(fake.sent[-2:]==[('Emulation.setTimezoneOverride','p3'),('Runtime.runIfWaitingForDebugger','t3')],'timezone_not_queued_before_tab_resume')
    require(not hs.popup['timezone'],'test_requires_outstanding_timezone_ack')
    fake.ack();hs.tick()
    fake.ack();hs.tick()
    require(facts['opener_bound_pages']==1 and facts['timezone_queued_before_tab_resume'] and facts['new_page_timezone_ack'] and facts['new_tab_resume_ack'],'popup_correlation_or_guard_receipt')
    fake=FakePipe();direct_facts=dict(tab_attached=0,page_attached=0,unknown_root_count=0,opener_bound_pages=0)
    hs=PopupAttachHandshake(fake,'anchor','Asia/Almaty',direct_facts,direct_page=True)
    attached('page','popup-direct','pd',waiting=True,opener='anchor')
    hs.tick()
    require(fake.sent==[('Emulation.setTimezoneOverride','pd')],'direct_page_resumed_before_timezone_ack')
    fake.ack();hs.tick()
    require(fake.sent[-1]==('Runtime.runIfWaitingForDebugger','pd'),'direct_page_resume_missing')
    fake.ack();hs.tick()
    require(direct_facts['new_page_waiting'] and direct_facts['new_page_timezone_ack'] and direct_facts['new_page_resume_ack'],'direct_page_guard_receipt')
    fake=FakePipe();hs=PopupAttachHandshake(fake,'anchor','Asia/Almaty',dict(tab_attached=0,page_attached=0,unknown_root_count=0,opener_bound_pages=0),direct_page=True)
    attached('page','unsafe-popup','unsafe',waiting=False,opener='anchor')
    try:hs.tick()
    except AssertionError:pass
    else:raise AssertionError('direct_page_unpaused_popup_accepted')
    fake=FakePipe();late_facts=dict(tab_attached=0,page_attached=0,unknown_root_count=0,opener_bound_pages=0)
    hs=PopupAttachHandshake(fake,'anchor','Asia/Almaty',late_facts,direct_page=True)
    attached('page','early-child','early',waiting=True)
    hs.tick();fake.ack();hs.tick()
    require(hs.popup is None and fake.sent==[('Emulation.setTimezoneOverride','early')],'unclassified_page_resumed')
    fake.events.append({'method':'Target.targetInfoChanged','params':{'targetInfo':{'targetId':'early-child','openerId':'anchor'}}})
    hs.tick()
    require(fake.sent[-1]==('Runtime.runIfWaitingForDebugger','early'),'late_opener_not_resumed_after_timezone_ack')
    fake.ack();hs.tick()
    require(late_facts['opener_bound_pages']==1 and late_facts['new_page_waiting'] and late_facts['new_page_timezone_ack'] and late_facts['new_page_resume_ack'],'late_opener_lifecycle_not_preserved')
    fake=FakePipe();manual_facts=dict(tab_attached=0,page_attached=0,unknown_root_count=0,opener_bound_pages=0)
    hs=PopupAttachHandshake(fake,'anchor','Asia/Almaty',manual_facts,direct_page=True,manual_fallback=True)
    hs.update_info({'type':'page','targetId':'unrelated','openerId':'other'})
    require(not fake.sent,'manual_attach_unrelated_target')
    hs.update_info({'type':'page','targetId':'owned-child','openerId':'anchor'})
    hs.update_info({'type':'page','targetId':'owned-child','openerId':'anchor'})
    require(fake.sent==[('Target.attachToTarget',None)],'manual_attach_duplicate_or_missing')
    fake.pending[1]['response']={'result':{'sessionId':'manual-child'}};hs.tick();hs.tick()
    require(hs.popup and not hs.popup['waiting'],'manual_attach_falsely_claimed_pause')
    fake.ack();hs.tick()
    require(manual_facts['new_page_timezone_ack'] and not manual_facts.get('new_page_resume_ack'),'manual_attach_guard_receipt')
    fake=FakePipe();other_facts=dict(tab_attached=0,page_attached=0,unknown_root_count=0,opener_bound_pages=0)
    hs=PopupAttachHandshake(fake,'anchor','Asia/Almaty',other_facts,direct_page=True)
    fake.events.append({'method':'Target.targetCreated','params':{'targetInfo':{'type':'other','targetId':'early-other'}}})
    attached('other','early-other','other-session',waiting=True)
    hs.tick();fake.ack();hs.tick()
    require(fake.sent==[('Emulation.setTimezoneOverride','other-session')],'unclassified_other_resumed')
    fake.events.append({'method':'Target.targetInfoChanged','params':{'targetInfo':{'type':'page','targetId':'early-other','openerId':'anchor'}}})
    hs.tick();fake.ack();hs.tick()
    require(hs.popup['initial_type']=='other' and hs.popup['current_type']=='page','early_other_transition_lost')
    require(other_facts['created_type_categories']==['other'] and other_facts['new_page_waiting'] and other_facts['new_page_resume_ack'],'early_other_guard_receipt')
    fake=FakePipe();queued_facts=dict(tab_attached=0,page_attached=0,unknown_root_count=0,opener_bound_pages=0)
    hs=PopupAttachHandshake(fake,'anchor','Asia/Almaty',queued_facts,direct_page=True,queue_page_resume=True)
    attached('other','queued-early','queued-session',waiting=True)
    hs.tick()
    require(fake.sent==[('Emulation.setTimezoneOverride','queued-session'),('Runtime.runIfWaitingForDebugger','queued-session')],'same_session_queue_order')
    require(queued_facts['page_timezone_queued_before_resume'] and not queued_facts['page_timezone_acked_before_resume'],'queued_mode_falsely_claimed_ack')
    fake.ack();hs.tick()
    hs.update_info({'type':'page','targetId':'queued-early','openerId':'anchor'});hs.tick()
    require(queued_facts['new_page_timezone_ack'] and queued_facts['new_page_resume_ack'],'queued_mode_late_binding_receipts')
    fake=FakePipe();channel_facts=dict(tab_attached=0,page_attached=0,unknown_root_count=0,opener_bound_pages=0)
    hs=PopupAttachHandshake(fake,'anchor','Asia/Almaty',channel_facts,direct_page=True,queue_page_resume=True,channel_probe=True)
    attached('other','channel-child','channel-session',waiting=True)
    hs.tick()
    require(fake.sent[-3:]==[('Browser.getVersion',None),('Page.getFrameTree','channel-session'),('Performance.getMetrics','channel-session')],'parallel_channel_probe_methods')
    for identifier,(kind,_,_) in hs.jobs.items():
        if kind=='diagnostic_browser_version':fake.pending[identifier]['response']={'result':{'product':'redacted'}}
        elif kind=='diagnostic_frame_tree':fake.pending[identifier]['response']={'result':{'frameTree':{'frame':{'url':'MUST_NOT_LOG'},'childFrames':[{'frame':{}}]}}}
        elif kind=='diagnostic_metrics':fake.pending[identifier]['response']={'error':{'code':-32000,'message':'MUST_NOT_LOG'}}
    hs.tick()
    require(channel_facts['child_channels']=={'browser_version':{'status':'ack'},'frame_tree':{'status':'ack','frame_count':2},'metrics':{'status':'rejected','error_code':-32000}},'channel_probe_redacted_receipt')
    print('Private pipe framing/bounds/child-only FD mapping/multiplexer self-test PASS')


class PopupAttachHandshake:
    """Record-only event handling; no synchronous RPC while window.open is held."""
    def __init__(self, pipe, parent_target, zone, facts, direct_page=False, known_roots=None, allowed_openers=None, manual_fallback=False, queue_page_resume=False, channel_probe=False):
        self.pipe=pipe;self.parent_target=parent_target;self.zone=zone;self.facts=facts;self.direct_page=direct_page
        self.tabs={};self.pages={};self.jobs={};self.popup=None;self.parent_tabs=set()
        self.channel_probe=channel_probe
        self.queue_page_resume=queue_page_resume
        self.manual_fallback=manual_fallback;self.manual_targets=set()
        self.known_roots=set(known_roots or [parent_target]);self.allowed_openers=set(allowed_openers or [parent_target])
    def send(self, method, params, session, kind, state):
        identifier=self.pipe.submit(method,params,session)
        self.jobs[identifier]=(kind,state,time.monotonic()+4)
    def events(self):
        for event in self.pipe.take_events():
            if event.get('method') in ('Target.targetInfoChanged','Target.targetCreated'):
                if event.get('method')=='Target.targetCreated':
                    types=self.facts.setdefault('created_type_categories',[])
                    require(len(types)<256,'created_type_facts_bound')
                    kind=event.get('params',{}).get('targetInfo',{}).get('type')
                    types.append(kind if kind in ('page','other','tab','browser','worker','service_worker','iframe') else 'unknown')
                self.update_info(event.get('params',{}).get('targetInfo',{}));continue
            if event.get('method')!='Target.attachedToTarget':continue
            params=event.get('params',{});info=params.get('targetInfo',{});session=params.get('sessionId')
            require(isinstance(session,str) and len(session)<=128,'attach_session_bound')
            waiting=params.get('waitingForDebugger') is True
            if info.get('type')=='tab' and not self.direct_page and session not in self.tabs:
                state={'session':session,'waiting':waiting,'resumed':False,'recursive':False}
                self.tabs[session]=state;self.facts['tab_attached']+=1
                self.send('Target.setAutoAttach',{'autoAttach':True,'waitForDebuggerOnStart':True,'flatten':True,'filter':[{'type':'page'},{'exclude':True}]},session,'recursive',state)
            elif info.get('type') in ('page','other') and session not in self.pages:
                tab_session=event.get('sessionId');tab=self.tabs.get(tab_session)
                if info.get('targetId')==self.parent_target and tab:self.parent_tabs.add(tab_session)
                popup=info.get('openerId') in self.allowed_openers
                state={'session':session,'waiting':waiting,'tab':tab,'popup':popup,'target':info.get('targetId'),'timezone':False,'knownroot':info.get('targetId') in self.known_roots,'opener_present':bool(info.get('openerId')),'initial_type':info.get('type'),'current_type':info.get('type')}
                self.pages[session]=state;self.facts['page_attached']+=1
                if popup:
                    if self.direct_page:require(waiting or info.get('targetId') in self.manual_targets,'direct_popup_not_observed_paused')
                    else:require(tab and tab['waiting'] and not tab['resumed'],'popup_without_held_parent_tab')
                    self.popup=state;self.facts['opener_bound_pages']+=1
                    self.facts['new_tab_waiting']=bool(tab and tab['waiting']);self.facts['new_page_waiting']=waiting
                elif info.get('targetId')!=self.parent_target:self.facts['unknown_root_count']+=1
                self.send('Emulation.setTimezoneOverride',{'timezoneId':self.zone},session,'timezone',state)
                state['timezone_queued']=True
                if self.queue_page_resume and waiting:
                    state['resume_sent']=True
                    self.facts['page_timezone_queued_before_resume']=True
                    self.facts['page_timezone_acked_before_resume']=False
                    self.send('Runtime.runIfWaitingForDebugger',{},session,'page_resume',state)
                if self.channel_probe and waiting and not state['knownroot']:
                    channels=self.facts.setdefault('child_channels',{})
                    for label,method,scope in [('browser_version','Browser.getVersion',None),('frame_tree','Page.getFrameTree',session),('metrics','Performance.getMetrics',session)]:
                        require(label not in channels,'child_probe_duplicate')
                        channels[label]={'status':'pending'}
                        self.send(method,{},scope,'diagnostic_'+label,state)
                if popup and not waiting:self.release_tab(state)
    def update_info(self,info):
        target=info.get('targetId')
        if self.manual_fallback and info.get('type')=='page' and info.get('openerId') in self.allowed_openers and target not in self.manual_targets and not any(p['target']==target for p in self.pages.values()):
            self.manual_targets.add(target)
            self.facts['manual_attachment_requested']=True
            self.send('Target.attachToTarget',{'targetId':target,'flatten':True},None,'manual_attach',dict(info))
        for state in self.pages.values():
            if state['target']!=info.get('targetId'):continue
            state['opener_present']=bool(info.get('openerId'))
            state['current_type']=info.get('type',state['current_type'])
            if state['popup'] or info.get('openerId') not in self.allowed_openers:continue
            if self.direct_page:require(state['waiting'] or state['target'] in self.manual_targets,'direct_popup_not_observed_paused')
            else:require(state['tab'] and state['tab']['waiting'],'popup_without_held_parent_tab')
            state['popup']=True;self.popup=state;self.facts['opener_bound_pages']+=1
            self.facts['new_page_waiting']=state['waiting']
            self.facts['new_tab_waiting']=bool(state['tab'] and state['tab']['waiting'])
            if state['timezone']:self.facts['new_page_timezone_ack']=True
            if state.get('page_resumed'):self.facts['new_page_resume_ack']=True
    def resume_page(self,state):
        if state.get('resume_sent') or not state['waiting'] or not state['timezone']:return
        if self.direct_page and not(state['knownroot'] or state['popup']):return
        state['resume_sent']=True
        self.send('Runtime.runIfWaitingForDebugger',{},state['session'],'page_resume',state)
    def tick(self):
        self.events()
        deferred_failure=None
        for identifier,(kind,state,deadline) in list(self.jobs.items()):
            entry=self.pipe.pending[identifier]
            if entry['response'] is None:
                if time.monotonic()>=deadline:
                    if kind.startswith('diagnostic_'):
                        self.facts['child_channels'][kind.removeprefix('diagnostic_')]={'status':'timeout'}
                        # Keep pending RPC mapping so late wire responses remain valid.
                        del self.jobs[identifier]
                    else:deferred_failure='async_'+kind+'_timeout'
                continue
            item=self.pipe.pending.pop(identifier)['response'];del self.jobs[identifier]
            if kind.startswith('diagnostic_'):
                label=kind.removeprefix('diagnostic_');fact=self.facts['child_channels'][label]
                if 'error' in item:
                    fact['status']='rejected'
                    code=item['error'].get('code')
                    if isinstance(code,int):fact['error_code']=code
                else:
                    fact['status']='ack';result=item.get('result',{})
                    if label=='metrics':fact['metrics_count']=len(result.get('metrics',[]))
                    elif label=='frame_tree':
                        def count_frames(tree):return 1+sum(count_frames(child) for child in tree.get('childFrames',[]))
                        fact['frame_count']=count_frames(result['frameTree']) if isinstance(result.get('frameTree'),dict) else 0
                continue
            require('error' not in item and isinstance(item.get('result'),dict),'async_'+kind+'_rejected')
            if kind=='manual_attach':
                session=item['result'].get('sessionId');require(isinstance(session,str),'manual_attach_session_missing')
                if session not in self.pages:
                    self.pipe.events.append({'method':'Target.attachedToTarget','params':{'targetInfo':state,'sessionId':session,'waitingForDebugger':False}})
            elif kind=='recursive':state['recursive']=True;self.facts['tab_recursive_ack']=True
            elif kind=='timezone':
                state['timezone']=True
                if state['popup']:self.facts['new_page_timezone_ack']=True
                if state['waiting']:self.resume_page(state)
                else:self.release_tab(state)
            elif kind=='page_resume':
                state['page_resumed']=True
                if state['popup']:self.facts['new_page_resume_ack']=True
                self.release_tab(state)
            elif kind=='tab_resume':
                state['resumed']=True
                if self.popup and self.popup['tab'] is state:self.facts['new_tab_resume_ack']=True
        if deferred_failure and not any(kind.startswith('diagnostic_') for kind,_,_ in self.jobs.values()):raise AssertionError(deferred_failure)
        # Recursive ACK can arrive after PAGE timezone ACK.
        self.facts['page_lifecycle']=[{'initial_type':p['initial_type'],'current_type':p['current_type'],'waiting':p['waiting'],'opener_present':p['opener_present'],'parent_match':p['popup'],'knownroot':p['knownroot'],'timezone_ack':p['timezone'],'resumed':bool(p.get('page_resumed'))} for p in self.pages.values()]
        for state in list(self.pages.values()):
            self.resume_page(state)
            if (state['timezone'] or (state['popup'] and state.get('timezone_queued'))) and (not state['waiting'] or state.get('page_resumed')):self.release_tab(state)
    def release_tab(self,page):
        if self.direct_page:return
        tab=page['tab']
        if not tab or not tab['waiting'] or tab['resumed'] or not tab['recursive'] or tab.get('resume_sent'):return
        require(page.get('timezone_queued'),'tab_release_without_queued_timezone')
        tab['resume_sent']=True
        if page['popup']:
            self.facts['timezone_queued_before_tab_resume']=True
            self.facts['tab_guard_before_resume']=page['timezone']
        self.send('Runtime.runIfWaitingForDebugger',{},tab['session'],'tab_resume',tab)


def popup_pause_probe(pipe, report, fixture_url, direct_page=False, early_other=False, queue_page_resume=False, channel_probe=False, driver=False):
    zone='Asia/Almaty'
    facts={'tab_attached':0,'page_attached':0,'new_tab_waiting':False,'new_page_waiting':False,
           'tab_recursive_ack':False,'new_page_timezone_ack':False,'new_page_resume_ack':False,
           'new_tab_resume_ack':False,'tab_guard_before_resume':False,'timezone_queued_before_tab_resume':False,'opener_bound_pages':0,'unknown_root_count':0}
    facts['mode']='early_other_queue_page_resume' if queue_page_resume else ('early_other_page' if early_other else ('direct_page' if direct_page else 'tab_page'))
    report['pause_handshake']=facts
    page=None;targets=[];discovery_deadline=time.monotonic()+8
    while time.monotonic()<discovery_deadline:
        targets=pipe.call('Target.getTargets',{'filter':[{'type':'tab'},{'type':'page'},{'type':'other'},{'exclude':True}]},timeout=3)['targetInfos']
        page=next((t for t in targets if t.get('type')=='page' and t.get('url') in ('','about:blank')),None)
        fixture=next((t for t in targets if t.get('type')=='page' and t.get('url')==fixture_url),None)
        if page and fixture:break
        time.sleep(.05)
    facts['initial_target_types']={kind:sum(t.get('type')==kind for t in targets) for kind in ('tab','page')}
    require(page is not None and fixture is not None,'owned_two_root_pages_missing')
    parent_target=fixture['targetId']
    parent_session=pipe.call('Target.attachToTarget',{'targetId':parent_target,'flatten':True},timeout=3)['sessionId']
    ready_deadline=time.monotonic()+3
    while True:
        ready=pipe.call('Runtime.evaluate',{'expression':'window.__ownedRootReady===true','returnByValue':True},timeout=2,session=parent_session)
        if ready.get('result',{}).get('value') is True:break
        require(time.monotonic()<ready_deadline,'owned_root_first_chunk_not_ready');time.sleep(.02)
    pipe.call('Emulation.setTimezoneOverride',{'timezoneId':zone},timeout=3,session=parent_session)
    discovery_filter=[{'type':'page'},{'type':'other'},{'exclude':True}] if early_other else [{'type':'tab'},{'type':'page'},{'type':'other'},{'exclude':True}]
    pipe.call('Target.setDiscoverTargets',{'discover':True,'filter':discovery_filter},timeout=3)
    facts['stage']='browser_direct_page_autoattach' if direct_page else 'browser_tab_autoattach'
    auto_filter=[{'type':'page'},{'type':'other'},{'exclude':True}] if early_other else [{'type':'page' if direct_page else 'tab'},{'exclude':True}]
    pipe.call('Target.setAutoAttach',{'autoAttach':True,'waitForDebuggerOnStart':True,'flatten':True,'filter':auto_filter},timeout=3)
    frame_info=pipe.call('Page.getFrameTree',timeout=3,session=parent_session)
    parent_frame=frame_info.get('frameTree',{}).get('frame',{}).get('id')
    allowed_openers={parent_target}
    if isinstance(parent_frame,str):allowed_openers.add(parent_frame)
    known_roots={t['targetId'] for t in targets if t.get('type')=='page'} if driver else {parent_target,page['targetId']}
    require(not driver or len(known_roots)==3,'standalone_three_roots_missing')
    handshake=PopupAttachHandshake(pipe,parent_target,zone,facts,direct_page,known_roots,allowed_openers,manual_fallback=direct_page and not early_other,queue_page_resume=queue_page_resume,channel_probe=channel_probe)
    settle=time.monotonic()+4
    while time.monotonic()<settle:
        pipe.pump(.02);handshake.tick()
        seen={state['target'] for state in handshake.pages.values()}
        if parent_target in seen and page['targetId'] in seen and not handshake.jobs:break
    require(not handshake.jobs and parent_target in seen and page['targetId'] in seen,'root_attachments_not_settled')
    child_origin='http://localhost:'+str(urllib.parse.urlsplit(fixture_url).port)
    child_url=child_origin+'/owned-popup-cross'
    expression="""(()=>{window.__ownedPipeResults=[];window.__ownedInputTrusted=false;window.__ownedPopupNonNull=false;addEventListener('message',e=>{if(e.data&&e.data.ownedPipeProbe===true)window.__ownedPipeResults.push({zone:e.data.zone,offset:e.data.offset,opener:e.data.opener,source:e.source===window.__ownedPipePopup,origin:e.origin===CHILDORIGIN})});const b=document.createElement('button');b.textContent='Owned popup diagnostic';b.style.cssText='position:fixed;left:20px;top:20px;width:240px;height:60px;z-index:2147483647';b.onclick=e=>{window.__ownedInputTrusted=e.isTrusted;window.__ownedPipePopup=window.open(CHILDURL,'owned-private-pipe-popup','popup,width=460,height=420');window.__ownedPopupNonNull=!!window.__ownedPipePopup};document.documentElement.append(b);return true})()""".replace('CHILDORIGIN',json.dumps(child_origin)).replace('CHILDURL',json.dumps(child_url))
    facts['cross_site_fixture']=True
    pipe.call('Runtime.evaluate',{'expression':expression,'returnByValue':True},timeout=3,session=parent_session)
    pressed=pipe.submit('Input.dispatchMouseEvent',{'type':'mousePressed','x':100,'y':45,'button':'left','buttons':1,'clickCount':1},parent_session)
    released=pipe.submit('Input.dispatchMouseEvent',{'type':'mouseReleased','x':100,'y':45,'button':'left','buttons':0,'clickCount':1},parent_session)
    deadline=time.monotonic()+13;next_discovery=0;discovery=None
    while time.monotonic()<deadline:
        if discovery is None and time.monotonic()>=next_discovery:
            discovery=pipe.submit('Target.getTargets',{'filter':[{'type':'tab'},{'type':'page'},{'type':'other'},{'exclude':True}]})
            next_discovery=time.monotonic()+.2
        pipe.pump(.03);handshake.tick()
        if discovery is not None and pipe.pending[discovery]['response'] is not None:
            item=pipe.pending.pop(discovery)['response'];discovery=None
            require('error' not in item,'discovery_rejected')
            visible=item.get('result',{}).get('targetInfos',[]);require(len(visible)<=256,'target_discovery_bound')
            for info in visible:handshake.update_info(info)
            facts['observed_target_counts']={kind:sum(t.get('type')==kind for t in visible) for kind in ('tab','page')}
            facts['discovered_new_targets']=[{'type':t.get('type'),'opener_present':bool(t.get('openerId')),'parent_match':t.get('openerId') in allowed_openers,'urlcategory':'cross_fixture' if t.get('url')==child_url else ('blank' if t.get('url') in ('','about:blank') else 'other')} for t in visible if t.get('targetId') not in {x['targetId'] for x in targets}]
        if facts['new_page_timezone_ack'] and ((facts['new_page_resume_ack'] or facts.get('manual_attachment_requested')) if direct_page else facts['new_tab_resume_ack']):break
    require(facts['opener_bound_pages']>0,'requested_popup_not_opener_bound')
    if direct_page:require((facts['new_page_waiting'] and facts['new_page_resume_ack']) or facts.get('manual_attachment_requested'),'direct_page_pause_or_manual_attach_missing')
    else:
        require(facts['new_tab_waiting'],'requested_popup_not_observed_paused')
        require(facts['timezone_queued_before_tab_resume'] and facts['new_tab_resume_ack'],'tab_queue_or_resume_missing')
    require(facts['new_page_timezone_ack'] and (not facts['new_page_waiting'] or facts['new_page_resume_ack']),'new_page_guard_or_resume_missing')
    pipe.wait(pressed,timeout=2);pipe.wait(released,timeout=2)
    input_proof=pipe.call('Runtime.evaluate',{'expression':'({trusted:window.__ownedInputTrusted,popup:window.__ownedPopupNonNull})','returnByValue':True},timeout=2,session=parent_session).get('result',{}).get('value',{})
    facts['trusted_input']=input_proof.get('trusted') is True;facts['returned_window_proxy_nonnull']=input_proof.get('popup') is True
    require(facts['trusted_input'] and facts['returned_window_proxy_nonnull'],'trusted_input_or_window_proxy_missing')
    facts['stage']='first_script_receipt';proof=None
    for _ in range(20):
        response=pipe.call('Runtime.evaluate',{'expression':'window.__ownedPipeResults','returnByValue':True},timeout=2,session=parent_session)
        values=response.get('result',{}).get('value',[])
        if values:proof=values[0];break
        time.sleep(.02)
    require(isinstance(proof,dict),'popup_first_script_receipt_missing')
    require(proof.get('zone')==zone and proof.get('offset')==-300 and proof.get('opener') and proof.get('source') and proof.get('origin'),'popup_first_script_timezone_or_opener_mismatch')
    facts['first_script_zone']=proof['zone'];facts['first_script_offset']=proof['offset'];facts['opener_source_origin_verified']=True
    if handshake.popup:pipe.call('Target.closeTarget',{'targetId':handshake.popup['target']},timeout=3)
    report['checks'].append('actual_'+('DIRECT_PAGE_manual_attach_not_pause_proof' if facts.get('manual_attachment_requested') else ('DIRECT_PAGE_paused' if direct_page else 'TAB_PAGE_paused'))+'_timezone_ACK_cross_first_script_and_opener')


def _valid_fd(fd):
    try: os.fstat(fd); return True
    except OSError: return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe'); parser.add_argument('--cef'); parser.add_argument('--out')
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--popup-pause', action='store_true')
    parser.add_argument('--direct-page',action='store_true',help='Diagnostic: discover first, global PAGE-only pause')
    parser.add_argument('--early-other',action='store_true',help='Diagnostic: include only early OTHER and PAGE; no manual fallback')
    parser.add_argument('--queue-page-resume',action='store_true',help='Diagnostic only: queue timezone then resume SAME PAGE before timezone ACK')
    parser.add_argument('--standalone-driver',action='store_true',help='Use CI-only pure CEF driver with three native roots')
    parser.add_argument('--observer-phase',choices=('none','immediate','posted'),default='none',help='Standalone-only native observer timing comparison')
    parser.add_argument('--driver-top-level',action='store_true',help='Standalone diagnostic top-level control')
    parser.add_argument('--channel-probe',action='store_true',help='Diagnostic only: parallel browser/frame/IO liveness on early paused child')
    args = parser.parse_args()
    if args.self_test: self_test(); return 0
    require(os.environ.get('GITHUB_ACTIONS') == 'true', 'disposable_runner_required')
    require(args.exe and args.cef and args.out, 'required_paths_missing')
    out = pathlib.Path(args.out).resolve(); out.mkdir(parents=True, exist_ok=False)
    report = {'schema': 1, 'diagnostic_only': True, 'product_acceptance': False, 'completed': False,
              'platform': sys.platform, 'checks': [], 'cleanup_forced': False}
    process = pipe = xvfb = server = proxy = None
    identities = set(); observed_listeners = set(); temporary = tempfile.TemporaryDirectory(prefix='nb-private-pipe-')
    code = 1
    try:
        root = pathlib.Path(temporary.name); exe = pathlib.Path(args.exe).resolve(); cef = pathlib.Path(args.cef).resolve()
        require(exe.is_file() and cef.is_dir(), 'native_files_missing')
        report['application_sha256'] = hashlib.sha256(exe.read_bytes()).hexdigest()
        release = threading.Event()
        class Origin(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                if self.path=='/owned-popup-cross':
                    body=b'<!doctype html><script>opener.postMessage({ownedPipeProbe:true,zone:Intl.DateTimeFormat().resolvedOptions().timeZone,offset:new Date(2026,0,1).getTimezoneOffset(),opener:!!opener},"*")</script>'
                    self.send_response(200);self.send_header('Content-Type','text/html');self.send_header('Content-Length',str(len(body)));self.end_headers()
                    try:self.wfile.write(body);self.wfile.flush()
                    except (BrokenPipeError,ConnectionResetError):pass
                    return
                if self.path!='/owned-pipe-probe':self.send_error(404);return
                first=b'<!doctype html><script>window.__ownedRootReady=true</script>'
                first+=b' '*(4096-len(first));tail=b' '*4096
                self.send_response(200);self.send_header('Content-Type','text/html');self.send_header('Content-Length',str(len(first)+len(tail)));self.end_headers()
                try:
                    self.wfile.write(first);self.wfile.flush()
                    release.wait(timeout=20)
                    self.wfile.write(tail);self.wfile.flush()
                except (BrokenPipeError,ConnectionResetError):pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Origin); server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = 'http://127.0.0.1:' + str(server.server_port) + '/owned-pipe-probe'
        origin_port = server.server_port
        class Proxy(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                target = urllib.parse.urlsplit(self.path)
                if target.scheme != 'http' or target.hostname not in ('127.0.0.1','localhost') or target.port != origin_port:
                    self.send_error(403); return
                upstream = http.client.HTTPConnection('127.0.0.1', origin_port, timeout=16)
                try:
                    upstream.request('GET', target.path or '/')
                    response = upstream.getresponse()
                    length=int(response.getheader('Content-Length','0'));require(0<length<=MAX_FRAME,'owned_proxy_body_bound')
                    self.send_response(response.status);self.send_header('Content-Length',str(length));self.send_header('Content-Type','text/html');self.end_headers()
                    remaining=length
                    while remaining:
                        chunk=response.read1(min(4096,remaining))
                        if not chunk:break
                        self.wfile.write(chunk);self.wfile.flush();remaining-=len(chunk)
                except (OSError, http.client.HTTPException): pass
                finally: upstream.close()
        proxy = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Proxy); proxy.daemon_threads = True
        threading.Thread(target=proxy.serve_forever, daemon=True).start()

        profile = root / 'profile'; profile.mkdir()
        context_key = secrets.token_hex(32)
        bootstrap = root / 'route.json'; bootstrap.write_text(json.dumps({'inherit': {'key': context_key, 'proxy': 'http://127.0.0.1:' + str(proxy.server_port), 'allow_non_proxied_udp': False}, 'bindings': []}))
        env = {**os.environ, 'CEF_PATH': str(cef), 'NEXUSBRO_TEST_DATA': str(root / 'data'), 'NEXUSBRO_PROBA': '0'}
        if sys.platform == 'win32': env['PATH'] = str(cef) + os.pathsep + env.get('PATH', '')
        else:
            env.update(LD_LIBRARY_PATH=str(cef), HOME=str(root / 'home'), XDG_CONFIG_HOME=str(root / 'config'), XDG_CACHE_HOME=str(root / 'cache'))
            r, w = os.pipe()
            try:
                xvfb = subprocess.Popen(['Xvfb', '-displayfd', str(w), '-screen', '0', '1024x768x24', '-nolisten', 'tcp', '-noreset'], pass_fds=(w,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                os.close(w); w = None
                require(select.select([r], [], [], 15)[0], 'xvfb_timeout')
                display = os.read(r, 32).decode().strip(); require(display.isdigit(), 'xvfb_display_invalid'); env['DISPLAY'] = ':' + display
            finally:
                os.close(r)
                if w is not None: os.close(w)
        native_args = [str(exe), '--nb-dvizhok', '--nb-cookie-probe', '--user-data-dir=' + str(profile), '--nb-route-bootstrap=' + str(bootstrap), '--remote-debugging-pipe']
        if args.standalone_driver:
            native_args += ['--probe-observer-phase='+args.observer_phase,'--probe-cef='+str(cef),'--probe-style-log='+str(out/'native-style.log')]
            if args.driver_top_level:native_args.append('--probe-top-level')
        process, read_fd, write_fd = spawn_pipe(native_args, env)
        pipe = Pipe(read_fd, write_fd)
        plan = {'key': base64.b64encode(secrets.token_bytes(32)).decode(), 'scope': {'profile_key': hashlib.sha256(b'owned-pipe-probe').hexdigest(), 'context_key': context_key, 'generation': 1, 'attempt': 1}, 'sealed': None, 'url': url}
        process.stdin.write(json.dumps(plan).encode() + b'\n'); process.stdin.flush()
        before = listen_sample(process, identities); observed_listeners.update(before)
        version = pipe.call('Browser.getVersion')
        require(isinstance(version.get('product'), str) and isinstance(version.get('protocolVersion'), str), 'browser_version_schema')
        report['checks'].append('actual_browser_getVersion_response')
        if args.standalone_driver:
            style_deadline=time.monotonic()+8
            style_path=out/'native-style.log'
            while True:
                style_lines=style_path.read_text().splitlines() if style_path.exists() else []
                created=[line for line in style_lines if line.startswith('CEF_PROBE created browser=')]
                require(len(style_lines)<=512 and all(len(line)<=128 for line in style_lines),'native_style_receipt_bound')
                require(all(line.endswith(' chrome=true') for line in created),'native_style_not_chrome')
                if len(created)>=3:break
                require(time.monotonic()<style_deadline,'native_style_roots_missing');time.sleep(.02)
            report['native_style']={'initial_roots':len(created),'all_chrome':True,'surface':'top-level' if args.driver_top_level else 'child'}
            report['checks'].append('actual_browser_host_runtime_style_chrome_roots')
        if args.popup_pause:popup_pause_probe(pipe,report,url,args.direct_page,args.early_other,args.queue_page_resume,args.channel_probe,args.standalone_driver)
        deadline = time.monotonic() + 10; target = None
        while time.monotonic() < deadline:
            observed_listeners.update(listen_sample(process, identities))
            targets = pipe.call('Target.getTargets', timeout=6).get('targetInfos')
            require(isinstance(targets, list) and len(targets) <= 256, 'target_list_schema')
            target = next((t for t in targets if t.get('type') == 'page' and t.get('url') == url), None)
            if target is None: target = next((t for t in targets if t.get('type') == 'page' and t.get('url') in ('', 'about:blank')), None)
            if target: break
            time.sleep(.05)
        require(target is not None and isinstance(target.get('targetId'), str) and len(target['targetId']) <= 128, 'owned_probe_target_missing')
        report['checks'].append('actual_owned_process_page_target_enumerated')
        if not args.popup_pause:
            pipe.call('Target.autoAttachRelated', {'targetId': target['targetId'], 'waitForDebuggerOnStart': False})
            report['checks'].append('browser_only_Target_autoAttachRelated_ack')
        after = listen_sample(process, identities); observed_listeners.update(after)
        report['tcp_listener_observation'] = {'before_count': len(before), 'after_count': len(after), 'observed_count': len(observed_listeners), 'owned_process_identities': len(identities)}
        require(not observed_listeners, 'owned_native_tcp_listener_present')
        report['checks'].append('owned_native_tree_has_no_TCP_LISTEN_before_or_after_pipe_calls')
        report['completed'] = True; code = 0
        release.set()
        try: process.wait(timeout=22)
        except subprocess.TimeoutExpired: pass
    except BaseException as error:
        report['failure_type'] = type(error).__name__
        report['failure_code'] = str(error) if isinstance(error, AssertionError) else 'native_pipe_diagnostic_error'
    finally:
        if process:
            alive = owned_tree(process, identities)
            if process.poll() is None or alive:
                report['cleanup_forced'] = True
                for p in reversed(alive):
                    try: p.kill()
                    except psutil.NoSuchProcess: pass
                if process.poll() is None: process.kill()
                process.wait(timeout=10)
                psutil.wait_procs(alive, timeout=5)
            report['native_exit_code'] = process.returncode
            report['owned_tree_gone'] = not owned_tree(process, identities)
            if not report['owned_tree_gone']: report['completed'] = False; code = 1
            try: process.stdin.close()
            except OSError: pass
        if pipe: pipe.close()
        if proxy: proxy.shutdown(); proxy.server_close()
        if server: server.shutdown(); server.server_close()
        if xvfb: xvfb.terminate(); xvfb.wait(timeout=5)
        temporary.cleanup()
        (out / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({'completed': report['completed'], 'diagnostic_only': True, 'cleanup_forced': report['cleanup_forced']}))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
