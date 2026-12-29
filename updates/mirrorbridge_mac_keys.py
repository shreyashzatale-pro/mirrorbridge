#!/usr/bin/env python3
"""MirrorBridge 4.1 Mac viewer update. No authentication, sharing, or network changes."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime

BASE = Path.home() / "MirrorBridge"
TARGET = BASE / "mirrorbridge_mac.py"
MARKER = "# MirrorBridge Mac viewer shortcuts and redraw update"

def once(s, old, new):
    if s.count(old) != 1:
        raise RuntimeError("Unexpected installed source; no changes made. Send the error to ChatGPT.")
    return s.replace(old, new, 1)

def patch(s):
    if MARKER in s:
        return s
    s = once(s, '''    def send(m):
        hub=state["hub"]
        if hub:hub.gui_send(m)''', '''    # MirrorBridge Mac viewer shortcuts and redraw update
    def send(m):
        hub=state["hub"]
        if not hub or not hub.auth or not hub.phone_share or not hub.phone_control or hub.stop.is_set():
            phone_status.set("Connect your phone and enable phone screen sharing and control")
            return
        hub.gui_send(m)''')
    s = once(s, '''    def drag_start(e):
        if e.state&1:''', '''    def drag_start(e):
        canvas.focus_set()
        state["down_pixel"]=(e.x,e.y)
        if e.state&1:''')
    s = once(s, '''        if abs(old[0]-new[0])+abs(old[1]-new[1])<.03:send(''', '''        px,py=state.get("down_pixel",(e.x,e.y))
        if (e.x-px)**2+(e.y-py)**2<49:send(''')
    s = once(s, '''    def scroll_phone(e):
        a=point(e)
        if a:
            dst=max(0.02,min(.98,a[1]+(.25 if e.delta>0 else -.25)))
            send({"type":"swipe","x":a[0],"y":a[1],"toX":a[0],"toY":dst})
    canvas.bind("<MouseWheel>",scroll_phone)''', '''    def phone_swipe(x,y,direction,horizontal=False):
        hub=state["hub"]
        if not hub or not hub.auth or not hub.phone_share or not hub.phone_control or hub.stop.is_set():
            return
        now=time.monotonic()
        # Avoid overlapping Android accessibility gestures on high-rate trackpads.
        if now-state.get("last_phone_scroll",0)<.28:return
        state["last_phone_scroll"]=now
        if horizontal:
            x=max(.25,min(.75,x))
            dst=(max(.02,min(.98,x+.30*direction)),y)
        else:
            y=max(.25,min(.75,y))
            dst=(x,max(.02,min(.98,y+.30*direction)))
        send({"type":"swipe","x":x,"y":y,"toX":dst[0],"toY":dst[1]})
    def scroll_phone(e,horizontal=False):
        a=point(e)
        if a and e.delta:phone_swipe(*a,1 if e.delta>0 else -1,horizontal)
        return "break"
    canvas.bind("<MouseWheel>",scroll_phone)
    canvas.bind("<Shift-MouseWheel>",lambda e:scroll_phone(e,True))
    for key,direction,horizontal in (("Up",1,False),("Down",-1,False),("Left",1,True),("Right",-1,True)):
        canvas.bind("<"+key+">",lambda e,d=direction,h=horizontal:(phone_swipe(.5,.5,d,h),"break")[1])''')
    s = once(s, '''    text=tk.Entry(controls,width=24);text.pack(side="left",padx=6)''', '''    def key_phone(key):
        send({"type":"key","key":key})
        return "break"
    for letter,number,key in (("h","1","home"),("b","2","back"),("r","3","recents")):
        root.bind("<Command-"+number+">",lambda e,k=key:key_phone(k))
        # Different Tk versions use Option or Mod2 on macOS.
        for modifier in ("Control-Option","Control-Alt","Control-Mod2"):
            try:root.bind("<"+modifier+"-"+letter+">",lambda e,k=key:key_phone(k))
            except tk.TclError:pass
    text=tk.Entry(controls,width=24);text.pack(side="left",padx=6)''')
    s = once(s, '''canvas.create_text(24,24,text="Start screen sharing on your phone",fill="#a8c5da",anchor="nw")''', '''canvas.create_text(24,24,text="Start screen sharing on your phone",fill="#a8c5da",anchor="nw",tags="placeholder")''')
    s = once(s, '''                canvas.delete("all");canvas.create_image(l,t,anchor="nw",image=state["photo"])''', '''                canvas.delete("placeholder")
                if canvas.find_withtag("phone_frame"):
                    canvas.coords("phone_frame",l,t)
                    canvas.itemconfigure("phone_frame",image=state["photo"])
                else:
                    canvas.create_image(l,t,anchor="nw",image=state["photo"],tags="phone_frame")''')
    compile(s, str(TARGET), "exec")
    return s

def atomic_replace(target, data):
    fd, name = tempfile.mkstemp(prefix=".mirrorbridge-viewer-",dir=target.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        os.chmod(name,target.stat().st_mode & 0o777)
        os.replace(name,target)
    finally:
        if os.path.exists(name):os.unlink(name)

def main():
    if sys.platform != "darwin":
        raise RuntimeError("Run this on your Mac.")
    if not TARGET.is_file() or TARGET.is_symlink():
        raise RuntimeError("MirrorBridge installation not found.")
    if subprocess.run(["/usr/bin/pgrep","-f","mirrorbridge_mac.py --run"],stdout=subprocess.DEVNULL).returncode==0:
        raise RuntimeError("Stop sharing, then press Command+Q to quit MirrorBridge and run again.")
    original=TARGET.read_bytes()
    updated=patch(original.decode("utf-8")).encode("utf-8")
    if original==updated:
        print("MirrorBridge Mac viewer update already installed.")
    else:
        backup=BASE/("mirrorbridge_mac.before-viewer-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f")+".py")
        shutil.copy2(TARGET,backup)
        atomic_replace(TARGET,updated)
        print("Updated Mac viewer. Previous source:",backup)
    print("Android APK, paired identity, password, transport and startup settings unchanged.")
    print("In viewer: Command+1 Home, Command+2 Back, Command+3 Recent.")
    print("Click the phone image, then use arrow keys to scroll. Shift+scroll for horizontal.")
    subprocess.run(["/usr/bin/open",str(Path.home()/"Applications/MirrorBridge.app")],check=True)

if __name__=="__main__":
    try:main()
    except (Exception,KeyboardInterrupt) as e:sys.exit("MirrorBridge: "+str(e))
