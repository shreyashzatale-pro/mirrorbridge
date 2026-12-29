#!/usr/bin/env python3
"""MirrorBridge: visible, user-approved, two-way screen sharing between your devices.
No cloud, remote shell, files, clipboard, audio or background startup. USB uses authorized ADB reverse only.
"""
import asyncio, base64, ctypes, hashlib, hmac, io, ipaddress, json, os
import queue, secrets, shutil, ssl, struct, subprocess, sys, tempfile, threading, time
from pathlib import Path

HOME=Path.home()
BASE=HOME/"MirrorBridge"
PRIVATE=BASE/"private"
CERT=PRIVATE/"server.pem"
KEY=PRIVATE/"server.key"
CFG=PRIVATE/"settings.json"
APP=HOME/"Applications"/"MirrorBridge.app"
PORT=8767
MAX_PACKET=800_000
MAX_SECONDS=8*3600
LOGICAL_NAME="mirrorbridge.invalid"
CAP_SIZE=(1600,1050)

def secure_dir(p):
    p.mkdir(mode=0o700,parents=True,exist_ok=True)
    if p.is_symlink() or not p.is_dir() or p.stat().st_uid!=os.getuid():raise RuntimeError("Unsafe private folder")
    p.chmod(0o700)

def write_private(path,data):
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def password_hash(p,salt):
    return hashlib.scrypt(p.encode(),salt=salt,n=2**14,r=8,p=1).hex()

def create_identity():
    secure_dir(PRIVATE)
    if CERT.exists()!=KEY.exists():raise RuntimeError("Incomplete certificate setup")
    if not CERT.exists():
        with tempfile.TemporaryDirectory(dir=PRIVATE) as d:
            d=Path(d)
            conf=d/"openssl.cnf"
            conf.write_text("[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN=mirrorbridge.invalid\n[ext]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:mirrorbridge.invalid\n")
            subprocess.run(["/usr/bin/openssl","req","-x509","-newkey","rsa:3072","-nodes","-sha256","-days","730","-config",str(conf),"-keyout",str(d/"key"),"-out",str(d/"cert")],check=True,capture_output=True)
            write_private(KEY,(d/"key").read_bytes())
            write_private(CERT,(d/"cert").read_bytes())
    for p in (CERT,KEY):
        if p.is_symlink() or not p.is_file() or p.stat().st_uid!=os.getuid():raise RuntimeError("Unsafe identity file")
        p.chmod(0o600)
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(CERT.read_text())).hexdigest()

def load_config():
    if CFG.is_symlink() or not CFG.is_file() or CFG.stat().st_uid!=os.getuid():raise RuntimeError("Pairing configuration unavailable")
    CFG.chmod(0o600);c=json.loads(CFG.read_text())
    if len(bytes.fromhex(c["secret"]))!=32 or len(bytes.fromhex(c["salt"]))!=32 or len(bytes.fromhex(c["digest"]))!=64:raise RuntimeError("Invalid settings")
    return c

def save_config(c):write_private(CFG,json.dumps(c).encode())

def address(mode="IPv6"):
    if mode=="USB":return "127.0.0.1"
    s=subprocess.check_output(["/sbin/ifconfig"],text=True)
    # Prefer Wi-Fi/Ethernet, never listen on :: or a link-local address.
    interface=None;found=[]
    for line in s.splitlines():
        if line and not line[0].isspace():interface=line.split(":")[0]
        f=line.split()
        if not interface or not interface.startswith("en") or not f or f[0]!="inet6" or any(k in f for k in ("deprecated","tentative","duplicated","detached")):continue
        try:
            ip=ipaddress.IPv6Address(f[1].split("%")[0])
            if ip.is_global and ip in ipaddress.IPv6Network("2000::/3"):found.append((interface,str(ip)))
        except (ValueError,IndexError):pass
    if not found:raise RuntimeError("No reachable-looking global IPv6 address on Wi-Fi/Ethernet")
    return sorted(found,key=lambda pair:pair[0]!="en0")[0][1]

def permission(framework,function,request=None):
    try:
        lib=ctypes.CDLL(framework)
        check=getattr(lib,function);check.argtypes=[];check.restype=ctypes.c_bool
        if check():return True
        if request:
            call=getattr(lib,request);call.argtypes=[];call.restype=ctypes.c_bool;call()
        return False
    except (OSError,AttributeError):return False

def screen_permission(request=False):
    return permission("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics","CGPreflightScreenCaptureAccess","CGRequestScreenCaptureAccess" if request else None)

def input_permission():
    return permission("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices","AXIsProcessTrusted")

PROFILES=((640,40,.25),(1000,58,.125),(1600,78,.083))
LOCAL_PROFILE=2
def frame(profile=1):
    from PIL import Image
    import Quartz as q
    session=q.CGSessionCopyCurrentDictionary()
    if not session or session.get("CGSSessionScreenIsLocked",False) or not session.get("kCGSSessionOnConsoleKey",True):raise PermissionError("Mac is locked or not on console")
    if not screen_permission():raise PermissionError("Screen Recording permission denied")
    with tempfile.TemporaryDirectory(prefix="frame-",dir=PRIVATE) as d:
        fp=Path(d)/"f.jpg"
        subprocess.run(["/usr/sbin/screencapture","-x","-m","-C","-t","jpg",str(fp)],check=True,timeout=5,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        with Image.open(fp) as im:
            edge,quality,_=PROFILES[profile]
            im.thumbnail((edge,edge),Image.Resampling.BILINEAR)
            out=io.BytesIO();im.convert("RGB").save(out,"JPEG",quality=quality)
            return out.getvalue()

def decode_frame(data):
    from PIL import Image
    if len(data)>MAX_PACKET:return None
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.format!="JPEG" or source.width>2048 or source.height>2048 or min(source.size)<1:return None
            return source.convert("RGB")
    except Exception:return None

def checked_text(text):
    return isinstance(text,str) and 1<=len(text)<=240 and all(32<=ord(c)<=126 or c in "\n\t" for c in text)

def normalized(v):
    return type(v) in (float,int) and 0<=v<=1

def control_valid(m):
    if not isinstance(m,dict):return False
    t=m.get("type")
    if t in ("tap","double","right","long","move"):return all(normalized(m.get(k)) for k in ("x","y"))
    if t=="scroll":return all(normalized(m.get(k)) for k in ("x","y")) and type(m.get("dy")) is int and -8<=m["dy"]<=8
    if t=="swipe":return all(normalized(m.get(k)) for k in ("x","y","toX","toY"))
    if t=="key":return m.get("key") in ("back","home","enter","escape","delete","left","right","up","down","recents","tab","space")
    if t=="text":return checked_text(m.get("text"))
    return False

def mac_control(m):
    import pyautogui as p,Quartz as q
    session=q.CGSessionCopyCurrentDictionary()
    if not session or session.get("CGSSessionScreenIsLocked",False) or not session.get("kCGSSessionOnConsoleKey",True):raise PermissionError("Mac is locked or not on console")
    if not input_permission():raise PermissionError("Input permission unavailable")
    rect=q.CGDisplayBounds(q.CGMainDisplayID())
    pos=lambda x,y:(rect.origin.x+x*max(1,rect.size.width-1),rect.origin.y+y*max(1,rect.size.height-1))
    p.PAUSE=.02
    t=m["type"]
    if t=="move":
        xy=pos(m["x"],m["y"]);q.CGEventPost(q.kCGHIDEventTap,q.CGEventCreateMouseEvent(None,q.kCGEventMouseMoved,xy,q.kCGMouseButtonLeft))
    elif t=="tap":p.click(*pos(m["x"],m["y"]))
    elif t=="double":p.doubleClick(*pos(m["x"],m["y"]),interval=.12)
    elif t in ("right","long"):p.rightClick(*pos(m["x"],m["y"]))
    elif t=="scroll":
        p.moveTo(*pos(m["x"],m["y"]));p.scroll(m["dy"])
    elif t=="swipe":
        p.moveTo(*pos(m["x"],m["y"]))
        try:p.dragTo(*pos(m["toX"],m["toY"]),duration=.16,button="left")
        finally:p.mouseUp()
    elif t=="text":p.write(m["text"],interval=.001)
    elif t=="key":
        key={"back":"esc","escape":"esc","delete":"backspace"}.get(m["key"],m["key"])
        p.press(key)

async def read_packet(reader,timeout=18):
    size=struct.unpack(">I",await asyncio.wait_for(reader.readexactly(4),timeout))[0]
    if not 1<=size<=MAX_PACKET:raise ValueError("Invalid packet size")
    data=await asyncio.wait_for(reader.readexactly(size),timeout)
    return data[:1],data[1:]

def packet(kind,data):
    size=1+len(data)
    if not 1<=size<=MAX_PACKET:raise ValueError("Packet too large")
    return struct.pack(">I",size)+kind+data

def json_data(m):return json.dumps(m,separators=(",",":"),ensure_ascii=True).encode()

def parse_json(data):
    if len(data)>8192:raise ValueError("Control packet too large")
    v=json.loads(data)
    if not isinstance(v,dict):raise ValueError("Invalid control packet")
    return v

class Hub:
    def __init__(self,c,ip,screen_gate,input_gate,preapprove,updates):
        self.c=c;self.ip=ip;self.screen_gate=screen_gate;self.input_gate=input_gate
        self.preapprove=preapprove;self.updates=updates;self.stop=threading.Event()
        self.loop=None;self.writer=None;self.tx=None;self.auth=False;self.busy=False
        self.profile=1
        self.view_mac=False;self.phone_share=False;self.phone_control=False
        self.latest=None;self.lock=threading.Lock();self.failures=[]
        self.deadline=time.monotonic()+MAX_SECONDS
        self.pairing=None;self.pair_lock=threading.Lock();self.reconnect=False;self.known_approved=False

    def note(self,kind,value):self.updates.put((kind,value))
    def image(self):
        with self.lock:im=self.latest;self.latest=None
        return im

    async def send(self,kind,data):
        w=self.writer;lock=self.tx
        if w is None or lock is None:return
        async with lock:
            if self.writer is not w:return
            w.write(packet(kind,data));await asyncio.wait_for(w.drain(),5)

    async def send_json(self,m):await self.send(b"J",json_data(m))

    def gui_send(self,m):
        if not self.loop or not self.auth or not self.phone_share or not self.phone_control or not control_valid(m):return
        asyncio.run_coroutine_threadsafe(self.send_json(m),self.loop)

    def revoke(self):
        self.screen_gate.clear();self.input_gate.clear();self.preapprove=False;self.reconnect=False;self.known_approved=False;self.cancel_pair()
        if self.loop and self.auth:asyncio.run_coroutine_threadsafe(self.send_json({"type":"mac_permissions","view":False,"control":False}),self.loop)

    def new_pair(self):
        with self.pair_lock:
            self.pairing=(f"{secrets.randbelow(100_000_000):08d}",secrets.token_hex(32),time.monotonic()+300)
            return self.pairing[:2]

    def cancel_pair(self,token=None):
        with self.pair_lock:
            if token is None or (self.pairing and self.pairing[1]==token):self.pairing=None

    def pair_valid(self,m):
        with self.pair_lock:
            a=self.pairing
            return bool(a and time.monotonic()<a[2] and isinstance(m.get("code"),str) and m["code"].isascii() and isinstance(m.get("token"),str) and m["token"].isascii() and hmac.compare_digest(a[0],m["code"]) and hmac.compare_digest(a[1],m["token"]))

    async def approve(self,new_pair=False):
        if not new_pair and self.reconnect and self.known_approved:return True
        if not new_pair and self.preapprove:
            self.preapprove=False
            return True
        ev=threading.Event();ans=[False]
        self.note("approve",(ev,ans,new_pair))
        until=time.monotonic()+40
        while not ev.is_set() and not self.stop.is_set() and time.monotonic()<until:await asyncio.sleep(.2)
        return ev.is_set() and ans[0] and not self.stop.is_set()

    async def captures(self):
        last_ip_check=0;last_frame=None;last_sent=0;last_error=0;failed=False
        while self.auth and not self.stop.is_set():
            if time.monotonic()>self.deadline:return
            if time.monotonic()-last_ip_check>10:
                try:
                    if await asyncio.to_thread(address,"USB" if self.ip=="127.0.0.1" else "IPv6")!=self.ip:
                        self.note("status","Address changed; restart and update the saved address on phone.")
                        self.stop.set();return
                except Exception:self.stop.set();return
                last_ip_check=time.monotonic()
            if self.view_mac and self.screen_gate.is_set():
                try:
                    profile=min(self.profile,LOCAL_PROFILE)
                    data=await asyncio.to_thread(frame,profile)
                    if failed:self.note("status","Mac capture recovered");failed=False
                    if self.auth and self.view_mac and self.screen_gate.is_set() and not self.stop.is_set() and len(data)<MAX_PACKET and (data!=last_frame or time.monotonic()-last_sent>2):
                        await self.send(b"F",data);last_frame=data;last_sent=time.monotonic()
                except PermissionError as exc:
                    self.view_mac=False;self.screen_gate.clear();self.input_gate.clear()
                    self.note("status","Mac sharing stopped: "+str(exc))
                    await self.send_json({"type":"mac_permissions","view":False,"control":False})
                    await self.send_json({"type":"error","message":"Mac sharing stopped: "+str(exc)+". Unlock and restart sharing on Mac."})
                except Exception as exc:
                    failed=True
                    if time.monotonic()-last_error>8:
                        last_error=time.monotonic()
                        msg="Capture paused: "+str(exc)[:180]+". Retrying while sharing remains authorized."
                        self.note("status",msg)
                        await self.send_json({"type":"error","message":msg})
                    await asyncio.sleep(2)
                await asyncio.sleep(PROFILES[min(self.profile,LOCAL_PROFILE)][2])
            else:last_frame=None;await asyncio.sleep(.10)

    async def heartbeat(self):
        while self.auth and not self.stop.is_set():
            await asyncio.sleep(3)
            if self.auth:await self.send_json({"type":"ping"})

    async def handle(self,reader,writer):
        if self.busy or self.stop.is_set() or time.monotonic()>self.deadline:
            writer.close();return
        self.busy=True;self.writer=writer;self.tx=asyncio.Lock()
        tasks=[]
        try:
            self.failures=[v for v in self.failures if time.monotonic()-v<900]
            if len(self.failures)>=5:raise PermissionError("Too many authentication attempts")
            challenge=secrets.token_bytes(32)
            await self.send_json({"type":"challenge","nonce":challenge.hex()})
            kind,data=await read_packet(reader,10)
            m=parse_json(data) if kind==b"J" else {}
            proof=hmac.new(bytes.fromhex(self.c["secret"]),challenge,hashlib.sha256).hexdigest()
            p=m.get("password")
            pairing=m.get("type")=="pair"
            valid=(self.pair_valid(m) if pairing else m.get("type")=="login" and isinstance(m.get("proof"),str) and m["proof"].isascii() and hmac.compare_digest(proof,m["proof"])) and isinstance(p,str) and 8<=len(p)<=64
            if valid:
                actual=await asyncio.to_thread(password_hash,p,bytes.fromhex(self.c["salt"]))
                valid=hmac.compare_digest(actual,self.c["digest"])
            if not valid:
                self.failures.append(time.monotonic());await self.send_json({"type":"error","message":"Pairing key or password incorrect."});return
            if not await self.approve(pairing):
                await self.send_json({"type":"error","message":"Mac approval denied or timed out."});return
            response={"type":"approved","view":self.screen_gate.is_set(),"control":self.screen_gate.is_set() and self.input_gate.is_set()}
            if pairing:
                # Recheck after local approval; closing the QR window cancels pairing.
                with self.pair_lock:
                    a=self.pairing
                    if not a or time.monotonic()>=a[2] or a[1]!=m["token"] or a[0]!=m["code"]:return
                    new=dict(self.c,secret=secrets.token_hex(32))
                    save_config(new);self.c.update(new);self.pairing=None
                    response["pair_secret"]=new["secret"]
                self.note("paired",None)
            self.auth=True;self.failures=[];self.known_approved=True
            self.note("status","Phone connected · verified & encrypted")
            await self.send_json(response)
            tasks=[asyncio.create_task(self.captures()),asyncio.create_task(self.heartbeat())]
            last_control=0;last_move=0
            while self.auth and not self.stop.is_set() and time.monotonic()<self.deadline:
                kind,data=await read_packet(reader)
                if kind==b"F":
                    if self.phone_share:
                        im=await asyncio.to_thread(decode_frame,data)
                        if im is not None:
                            with self.lock:self.latest=im
                    continue
                if kind!=b"J":raise ValueError("Unknown packet")
                m=parse_json(data);t=m.get("type")
                if t=="ping":continue
                if t=="stop":break
                if t=="view_mac":
                    self.view_mac=m.get("enabled") is True and self.screen_gate.is_set()
                    if m.get("enabled") and not self.view_mac:await self.send_json({"type":"error","message":"Mac has not enabled screen sharing."})
                elif t=="quality":
                    if self.view_mac and self.screen_gate.is_set() and type(m.get("profile")) is int and 0<=m["profile"]<=2:self.profile=m["profile"]
                elif t=="phone_share":
                    self.phone_share=m.get("enabled") is True
                    self.phone_control=self.phone_share and m.get("control") is True
                    if not self.phone_share:
                        with self.lock:self.latest=None
                    self.note("phone",(self.phone_share,self.phone_control))
                elif control_valid(m):
                    now=time.monotonic()
                    allowed=(now-last_move>=.012 if t=="move" else now-last_control>=.045)
                    if self.view_mac and self.screen_gate.is_set() and self.input_gate.is_set() and allowed:
                        if t=="move":last_move=now
                        else:last_control=now
                        try:await asyncio.to_thread(mac_control,m)
                        except Exception:
                            self.input_gate.clear()
                            await self.send_json({"type":"mac_permissions","view":self.screen_gate.is_set(),"control":False})
        except (asyncio.IncompleteReadError,TimeoutError,ConnectionError,ValueError,PermissionError,ssl.SSLError):pass
        finally:
            self.auth=False;self.view_mac=False;self.phone_share=False;self.phone_control=False
            for t in tasks:t.cancel()
            if tasks:await asyncio.gather(*tasks,return_exceptions=True)
            with self.lock:self.latest=None
            self.note("phone",(False,False));self.note("status","Phone disconnected")
            writer.close()
            try:await asyncio.wait_for(writer.wait_closed(),2)
            except Exception:pass
            self.writer=None;self.tx=None;self.busy=False

    async def run(self):
        self.loop=asyncio.get_running_loop()
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.minimum_version=ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(str(CERT),str(KEY))
        server=await asyncio.start_server(self.handle,self.ip,PORT,ssl=ctx,ssl_handshake_timeout=5,backlog=4)
        self.note("status","Ready · connect your phone")
        try:
            next_check=time.monotonic()+10
            while not self.stop.is_set() and time.monotonic()<self.deadline:
                if time.monotonic()>=next_check:
                    next_check=time.monotonic()+10
                    try:changed=await asyncio.to_thread(address,"USB" if self.ip=="127.0.0.1" else "IPv6")!=self.ip
                    except Exception:changed=True
                    if changed:self.note("status","Address changed. Restart Bridge and update the phone destination.");break
                await asyncio.sleep(.3)
        finally:
            self.stop.set();self.cancel_pair();self.screen_gate.clear();self.input_gate.clear();server.close();await server.wait_closed()
            if self.writer:self.writer.close()
            self.note("status","Stopped — no listener")
    def worker(self):
        try:asyncio.run(self.run())
        except Exception as e:self.note("status","Stopped: "+str(e)[:160])
        finally:self.note("finished",None)

def screen_layout(source,viewport,zoom=1,pan=(.5,.5)):
    sw,sh=source;vw,vh=viewport
    if min(sw,sh,vw,vh)<1:raise ValueError("invalid display size")
    scale=min(vw/sw,vh/sh)*max(1,min(4,zoom))
    w=max(1,round(sw*scale));h=max(1,round(sh*scale))
    x=round((vw-w)*(.5 if w<=vw else max(0,min(1,pan[0]))))
    y=round((vh-h)*(.5 if h<=vh else max(0,min(1,pan[1]))))
    return x,y,w,h

def gui():
    import tkinter as tk
    from tkinter import messagebox,simpledialog,ttk
    from PIL import Image,ImageTk
    fp=create_identity()
    root=tk.Tk();root.title("MirrorBridge 4.1");root.geometry("980x760");root.minsize(560,560)
    bg="#0c1725";panel="#152638";fg="#e4f0f8";accent="#65e8d4";muted="#9db7c8"
    root.configure(bg=bg);root.option_add("*Font","Helvetica 13")
    root.option_add("*Label.Background",bg);root.option_add("*Label.Foreground",fg)
    root.option_add("*Frame.Background",bg)
    style=ttk.Style(root);style.theme_use("clam")
    style.configure("TButton",background=panel,foreground=fg,borderwidth=0,padding=(12,9))
    style.map("TButton",background=[("active","#25445a"),("disabled",bg)],foreground=[("disabled","#64798b")])
    style.configure("TCheckbutton",background=bg,foreground=fg,padding=4)
    style.map("TCheckbutton",background=[("active",panel)],foreground=[("disabled","#64798b")])
    style.configure("Accent.TButton",background=accent,foreground="#092529")
    style.map("Accent.TButton",background=[("active","#9af5e6"),("disabled",panel)],foreground=[("disabled","#64798b")])
    if not CFG.exists():
        p=simpledialog.askstring("MirrorBridge password","Choose a password of 8–64 characters",show="*",parent=root)
        if not p or not 8<=len(p)<=64:root.destroy();return
        confirm=simpledialog.askstring("Confirm password","Confirm your password",show="*",parent=root)
        if confirm!=p:messagebox.showerror("Password","Passwords do not match.");root.destroy();return
        salt=secrets.token_bytes(32);save_config({"secret":secrets.token_hex(32),"salt":salt.hex(),"digest":password_hash(p,salt)})
    c=load_config();u=queue.Queue();state={"hub":None,"thread":None,"photo":None,"image_rect":None,"down":None,"frame":None,"dirty":True,"pan":[.5,.5],"last_size":None}
    gate=threading.Event();control_gate=threading.Event()
    status=tk.StringVar(value="Stopped");ipvar=tk.StringVar(value="—")
    view=tk.BooleanVar();control=tk.BooleanVar();pre=tk.BooleanVar();reconnect=tk.BooleanVar()
    setup=tk.Frame(root);setup.pack(fill="x")
    header=tk.Frame(setup);header.pack(fill="x",padx=22,pady=(18,3))
    tk.Label(header,text="MirrorBridge",font=("Helvetica",29,"bold"),fg=accent).pack(side="left")
    tk.Label(header,text="USB / IPv6",font=("Helvetica",12,"bold"),fg=muted).pack(side="right")
    tk.Label(setup,textvariable=status,wraplength=680,bg=panel,fg=accent,pady=10).pack(fill="x",padx=22,pady=(5,3))
    tk.Label(setup,textvariable=ipvar,wraplength=680,fg=muted,font=("Helvetica",11)).pack(pady=3)
    switches=tk.Frame(setup);switches.pack()
    a=ttk.Checkbutton(switches,text="Allow paired phone to view my Mac",variable=view);a.pack(anchor="w")
    b=ttk.Checkbutton(switches,text="Allow paired phone to control my Mac",variable=control);b.pack(anchor="w")
    d=ttk.Checkbutton(switches,text="Pre-approve one phone connection while away",variable=pre);d.pack(anchor="w")
    retry_check=ttk.Checkbutton(switches,text="Allow the same approved phone to reconnect during this run",variable=reconnect);retry_check.pack(anchor="w")
    transport_row=tk.Frame(setup);transport_row.pack(pady=3)
    tk.Label(transport_row,text="Connection").pack(side="left",padx=5)
    transport=ttk.Combobox(transport_row,values=("Direct IPv6","USB (offline)"),state="readonly",width=17)
    transport.current(1 if (BASE/"usb-mode").exists() else 0);transport.pack(side="left")
    def copy_address():
        hub=state.get("hub")
        if hub and not hub.stop.is_set():ip=hub.ip
        else:
            try:ip=address("USB" if transport.current()==1 else "IPv6")
            except Exception as exc:status.set(str(exc));return
        root.clipboard_clear();root.clipboard_append(ip);status.set("Address copied (no pairing secret)")
    ttk.Button(transport_row,text="Copy address",command=copy_address).pack(side="left",padx=5)
    quality_row=tk.Frame(setup);quality_row.pack()
    tk.Label(quality_row,text="Mac capture quality limit").pack(side="left")
    quality_choice=ttk.Combobox(quality_row,values=("Battery saver","Balanced","Sharp"),state="readonly",width=16);quality_choice.current(2);quality_choice.pack(side="left")
    def change_quality(event):
        global LOCAL_PROFILE
        LOCAL_PROFILE=quality_choice.current()
    quality_choice.bind("<<ComboboxSelected>>",change_quality)
    diagnostics=tk.Frame(setup);diagnostics.pack()
    def check_permissions():
        recording=screen_permission();access=input_permission()
        result="Screen Recording: "+("allowed" if recording else "not allowed")+" | Accessibility: "+("allowed" if access else "not allowed")
        if recording:
            def probe():
                try:
                    data=frame(0)
                    u.put(("status",result+f" | Capture test OK ({len(data)//1024} KB)"))
                except Exception as exc:u.put(("status",result+" | Capture test failed: "+str(exc)[:140]))
            status.set(result+" | Testing capture…")
            threading.Thread(target=probe,daemon=True).start()
        else:status.set(result)
    ttk.Button(diagnostics,text="Check permissions",command=check_permissions).pack(side="left")
    ttk.Button(diagnostics,text="Recording settings",command=lambda:subprocess.Popen(["open","x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"])).pack(side="left")
    ttk.Button(diagnostics,text="Accessibility settings",command=lambda:subprocess.Popen(["open","x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"])).pack(side="left")
    buttons=tk.Frame(setup);buttons.pack(pady=6)
    def start():
        if state["thread"] and state["thread"].is_alive():return
        mode="USB" if transport.current()==1 else "IPv6"
        try:ip=address(mode)
        except Exception as e:status.set(str(e));return
        if control.get() and not view.get():messagebox.showwarning("Permission","Mac control also requires screen viewing.");return
        if view.get() and not screen_permission(True):
            messagebox.showwarning("Permission required","Enable MirrorBridge / Python in Privacy & Security → Screen & System Audio Recording, then reopen.");return
        if control.get() and not input_permission():
            messagebox.showwarning("Permission required","Enable MirrorBridge / Python in Privacy & Security → Device Control and Data Access (Accessibility), then reopen.");return
        if not messagebox.askyesno("Start MirrorBridge?","Start "+mode+" sharing for up to 8 hours? Pairing, password and session approval are required. Stop when finished.",default="no"):return
        if mode=="USB":
            adb=HOME/"Library/Android/sdk/platform-tools/adb"
            try:
                listing=subprocess.check_output([str(adb),"devices"],text=True,timeout=6)
                devices=[line.split()[0] for line in listing.splitlines()[1:] if line.split()[1:]==["device"]]
                if len(devices)!=1:raise RuntimeError("Connect exactly one authorized Android phone by USB.")
                subprocess.run([str(adb),"-s",devices[0],"reverse","tcp:8767","tcp:8767"],check=True,timeout=8,capture_output=True)
            except Exception as exc:status.set("USB setup failed: "+str(exc)[:150]);return
            (BASE/"usb-mode").touch()
        else:(BASE/"usb-mode").unlink(missing_ok=True)
        gate.clear();control_gate.clear()
        if view.get():gate.set()
        if control.get():control_gate.set()
        hub=Hub(c,ip,gate,control_gate,pre.get(),u);hub.reconnect=reconnect.get();state["hub"]=hub
        state["thread"]=threading.Thread(target=hub.worker,daemon=True);state["thread"].start()
        ipvar.set("Connection: "+ip+" · Port "+str(PORT))
        for w in (a,b,d,retry_check,startbtn,transport):w.configure(state="disabled")
        stopbtn.configure(state="normal");revokebtn.configure(state="normal");pairbtn.configure(state="normal")
    def stop():
        hub=state["hub"]
        if hub:hub.revoke();hub.stop.set()
        close_pair()
    def revoke():
        hub=state["hub"]
        if hub:hub.revoke()
        status.set("Mac screen/control permission revoked for this run")
    pair_dialog={"window":None}
    def close_pair():
        w=pair_dialog.get("window")
        if w is not None:
            hub=state["hub"]
            if hub:hub.cancel_pair()
            pair_dialog["window"]=None;w.destroy()
    def show_pair():
        hub=state["hub"]
        if not hub or hub.stop.is_set() or hub.busy:return
        close_pair()
        try:import qrcode
        except ImportError:messagebox.showerror("QR unavailable","Run the upgrade installer to install the QR library.");return
        pin,token=hub.new_pair()
        payload="MB2|"+hub.ip+"|"+str(PORT)+"|"+fp+"|"+token
        w=tk.Toplevel(root);pair_dialog["window"]=w;w.title("Pair your phone");w.configure(bg=bg);w.resizable(False,False)
        tk.Label(w,text="Connect your phone",font=("Helvetica",23,"bold"),fg=accent).pack(pady=(16,4),padx=20)
        tk.Label(w,text="Scan QR on phone",fg=muted).pack()
        q=qrcode.QRCode(box_size=5,border=4);q.add_data(payload);q.make(fit=True)
        w.qr=ImageTk.PhotoImage(q.make_image(fill_color="black",back_color="white").convert("RGB"))
        tk.Label(w,image=w.qr,bg=bg).pack(padx=24,pady=8)
        tk.Label(w,text=pin[:4]+" "+pin[4:],font=("Menlo",30,"bold"),fg=accent).pack()
        remaining=tk.StringVar(value="Expires in 5:00")
        tk.Label(w,textvariable=remaining,fg=muted).pack()
        tk.Label(w,text="Enter PIN + password.\nApprove on Mac.",justify="center").pack(pady=5)
        def copy():
            root.clipboard_clear();root.clipboard_append(payload)
            remaining.set("Private QR details copied — paste on your phone")
        
        ttk.Button(w,text="Cancel pairing",command=close_pair).pack(pady=(2,14))
        w.protocol("WM_DELETE_WINDOW",close_pair)
        ends=time.monotonic()+300
        def timer():
            if pair_dialog.get("window") is not w:return
            seconds=max(0,int(ends-time.monotonic()))
            if not seconds:close_pair();return
            remaining.set(f"Expires in {seconds//60}:{seconds%60:02d}")
            w.after(1000,timer)
        timer()
    def update_address_qr():
        # Not a pairing key; the Android must already know this Mac certificate.
        hub=state["hub"]
        if not hub or hub.stop.is_set():return
        try:import qrcode
        except ImportError:return
        w=tk.Toplevel(root);w.title("Update Mac address");w.configure(bg=bg)
        payload="MBA|"+hub.ip+"|"+str(PORT)+"|"+fp
        q=qrcode.QRCode(box_size=5,border=4);q.add_data(payload);q.make(fit=True)
        w.qr=ImageTk.PhotoImage(q.make_image().convert("RGB"))
        tk.Label(w,text="Scan to update your saved Mac address",fg=accent).pack(padx=15,pady=12)
        tk.Label(w,image=w.qr).pack(padx=15,pady=4)
        ttk.Button(w,text="Close",command=w.destroy).pack(pady=12)
    def reset_pair():
        if state["thread"] and state["thread"].is_alive():
            messagebox.showwarning("Stop first","Stop the current connection before changing pairing.");return
        if not messagebox.askyesno("Reset pairing","Forget your old phone pairing and choose a new password?",default="no"):return
        p=simpledialog.askstring("New password","Choose 8–64 characters",show="*",parent=root)
        if not p or not 8<=len(p)<=64:return
        if simpledialog.askstring("Confirm","Confirm new password",show="*",parent=root)!=p:
            messagebox.showerror("Password","Passwords do not match");return
        salt=secrets.token_bytes(32)
        new={"secret":secrets.token_hex(32),"salt":salt.hex(),"digest":password_hash(p,salt)}
        save_config(new);c.clear();c.update(new);status.set("Pairing reset. Start and scan a fresh pairing QR.")
    startbtn=ttk.Button(buttons,text="Start",command=start,style="Accent.TButton");startbtn.pack(side="left",padx=4)
    stopbtn=ttk.Button(buttons,text="Stop",command=stop,state="disabled");stopbtn.pack(side="left",padx=4)
    pairbtn=ttk.Button(buttons,text="Pair · QR",command=show_pair,state="disabled");pairbtn.pack(side="left",padx=4)
    ttk.Button(buttons,text="Update address QR",command=update_address_qr).pack(side="left",padx=4)
    revokebtn=ttk.Button(buttons,text="Revoke Mac access",command=revoke,state="disabled");revokebtn.pack(side="left",padx=4)
    ttk.Button(setup,text="Reset pairing / password",command=reset_pair).pack(pady=2)
    phone_status=tk.StringVar(value="Phone screen not shared")
    phone_info=tk.Label(root,textvariable=phone_status);phone_info.pack(pady=4)
    canvas=tk.Canvas(root,bg="#101c2a",highlightthickness=0);canvas.pack(fill="both",expand=True,padx=12,pady=4)
    canvas.create_text(100,50,text="Start screen sharing on your phone",fill="#a8c5da",anchor="nw",tags="placeholder")
    def send(m):
        hub=state["hub"]
        if hub:hub.gui_send(m)
    def point(e):
        r=state["image_rect"]
        if not r:return None
        x,y,w,h=r
        if not (x<=e.x<=x+w and y<=e.y<=y+h):return None
        return ((e.x-x)/w,(e.y-y)/h)
    def drag_start(e):
        if e.state&1:
            state["pan_start"]=(e.x,e.y,*state["pan"]);state["down"]=None;return
        state["pan_start"]=None;state["down"]=point(e);state["down_at"]=time.monotonic()
    def drag_move(e):
        start=state.get("pan_start");r=state["image_rect"]
        if start and r:
            dx=max(1,r[2]-canvas.winfo_width());dy=max(1,r[3]-canvas.winfo_height())
            state["pan"]=[max(0,min(1,start[2]-(e.x-start[0])/dx)),max(0,min(1,start[3]-(e.y-start[1])/dy))]
            state["dirty"]=True
    def drag_end(e):
        if state.pop("pan_start",None):return
        old=state.pop("down",None);new=point(e)
        if old is None or new is None:return
        if abs(old[0]-new[0])+abs(old[1]-new[1])<.03:send({"type":"long" if time.monotonic()-state.get("down_at",0)>.55 else "tap","x":new[0],"y":new[1]})
        else:send({"type":"swipe","x":old[0],"y":old[1],"toX":new[0],"toY":new[1]})
    canvas.bind("<ButtonPress-1>",drag_start);canvas.bind("<ButtonRelease-1>",drag_end);canvas.bind("<B1-Motion>",drag_move)
    def scroll_phone(e):
        a=point(e)
        if a:
            dst=max(0.02,min(.98,a[1]+(.25 if e.delta>0 else -.25)))
            send({"type":"swipe","x":a[0],"y":a[1],"toX":a[0],"toY":dst})
    canvas.bind("<MouseWheel>",scroll_phone)
    controls=tk.Frame(root);controls.pack(pady=6)
    fullscreen=tk.BooleanVar()
    zoom=tk.DoubleVar(value=1)
    def set_full(enabled):
        fullscreen.set(enabled)
        if enabled:
            setup.pack_forget();zoom_bar.pack_forget()
        else:
            setup.pack(fill="x",before=phone_info);zoom_bar.pack(fill="x",padx=12,pady=(0,4))
        root.attributes("-fullscreen",enabled);state["dirty"]=True
        full_button.configure(text="Exit full screen" if enabled else "Full screen")
    def full():set_full(not fullscreen.get())
    root.bind("<Command-f>",lambda event:full())
    root.bind("<Escape>",lambda event:set_full(False) if fullscreen.get() else None)
    full_button=ttk.Button(controls,text="Full screen",command=full);full_button.pack(side="left",padx=3)
    ttk.Button(controls,text="Stop",command=stop).pack(side="left",padx=3)
    zoom_bar=tk.Frame(root);zoom_bar.pack(fill="x",padx=12,pady=(0,4))
    tk.Label(zoom_bar,text="Zoom").pack(side="left",padx=4)
    def fit():
        zoom.set(1);state["pan"]=[.5,.5];state["dirty"]=True
    ttk.Button(zoom_bar,text="Fit",command=fit).pack(side="left",padx=4)
    zoom_text=tk.StringVar(value="100%")
    tk.Label(zoom_bar,textvariable=zoom_text).pack(side="right",padx=8)
    def zoom_changed(value):
        zoom_text.set(f"{float(value)*100:.0f}%");state["dirty"]=True
    ttk.Scale(zoom_bar,from_=1,to=4,variable=zoom,command=zoom_changed).pack(side="left",fill="x",expand=True,padx=8)
    tk.Label(zoom_bar,text="Shift + drag to pan").pack(side="right",padx=4)
    for label,key in (("Back","back"),("Home","home"),("Recent","recents")):
        ttk.Button(controls,text=label,command=lambda k=key:send({"type":"key","key":k})).pack(side="left",padx=3)
    text=tk.Entry(controls,width=24);text.pack(side="left",padx=6)
    def send_text():
        if checked_text(text.get()):send({"type":"text","text":text.get()});text.delete(0,"end")
    ttk.Button(controls,text="Send text",command=send_text).pack(side="left",padx=3)
    def tick():
        try:
            while True:
                kind,value=u.get_nowait()
                if kind=="status":status.set(value)
                elif kind=="approve":
                    ev,ans,new_pair=value
                    ans[0]=messagebox.askyesno("Approve new phone?" if new_pair else "Allow paired phone?","QR code, PIN and password verified. Pair this phone and replace the previous pairing?" if new_pair else "Paired device and password verified. Allow this session?",default="no");ev.set()
                elif kind=="paired":
                    close_pair()
                elif kind=="phone":
                    active,enabled=value
                    phone_status.set("Phone shared · control "+("enabled" if enabled else "off") if active else "Phone screen not shared")
                    if not active:
                        canvas.delete("all");state["image_rect"]=None;state["photo"]=None;state["frame"]=None;state["dirty"]=True
                        canvas.create_text(24,24,text="Start screen sharing on your phone",fill="#a8c5da",anchor="nw")
                elif kind=="finished":
                    for w in (a,b,d,retry_check,startbtn):w.configure(state="normal")
                    transport.configure(state="readonly")
                    stopbtn.configure(state="disabled");revokebtn.configure(state="disabled");pairbtn.configure(state="disabled");close_pair()
        except queue.Empty:pass
        hub=state.get("hub")
        im=hub.image() if hub else None
        if im is not None:state["frame"]=im;state["dirty"]=True
        size=(max(1,canvas.winfo_width()),max(1,canvas.winfo_height()))
        if size!=state["last_size"]:state["last_size"]=size;state["dirty"]=True
        if state["frame"] is not None and state["dirty"]:
            im=state["frame"];vw,vh=size
            x,y,w,h=screen_layout(im.size,size,zoom.get(),state["pan"])
            # Crop before resizing; preserve exact full-image coordinate transform.
            l,t=max(0,x),max(0,y);r,b=min(vw,x+w),min(vh,y+h)
            if l<r and t<b:
                crop=((l-x)*im.width/w,(t-y)*im.height/h,(r-x)*im.width/w,(b-y)*im.height/h)
                rendered=im.resize((r-l,b-t),Image.Resampling.BILINEAR,box=crop)
                state["image_rect"]=(x,y,w,h)
                state["photo"]=ImageTk.PhotoImage(rendered)
                canvas.delete("all");canvas.create_image(l,t,anchor="nw",image=state["photo"])
            state["dirty"]=False
        root.after(40,tick)
    def close():stop();root.destroy()
    root.protocol("WM_DELETE_WINDOW",close);root.after(40,tick);root.mainloop()

def install():
    secure_dir(BASE)
    target=BASE/"mirrorbridge_mac.py"
    if Path(__file__).resolve()!=target.resolve():shutil.copyfile(__file__,target)
    import plistlib,shlex
    bundle=APP/"Contents";exe=bundle/"MacOS"/"MirrorBridge";exe.parent.mkdir(parents=True,exist_ok=True)
    (bundle/"Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable":"MirrorBridge","CFBundleIdentifier":"local.mirrorbridge.direct","CFBundleName":"MirrorBridge","CFBundlePackageType":"APPL","CFBundleVersion":"1"}))
    exe.write_text("#!/bin/sh\nexec "+shlex.quote(sys.executable)+" "+shlex.quote(str(target))+" --run\n")
    exe.chmod(0o755);print("Installed",APP)

if __name__=="__main__":
    if sys.platform!="darwin":sys.exit("Run on your MacBook.")
    if sys.argv[1:]==["--install"]:install()
    elif sys.argv[1:]==["--run"]:gui()
    else:sys.exit("Use --install or --run")
