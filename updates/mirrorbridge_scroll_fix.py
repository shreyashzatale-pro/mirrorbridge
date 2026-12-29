#!/usr/bin/env python3
"""Fix MirrorBridge 4.1 two-finger gestures, preserving pairing and startup preferences."""
from pathlib import Path
import os, sys, shutil, subprocess, tempfile, zipfile
HOME=Path.home()
BASE=HOME/"MirrorBridge"
PROJECT=HOME/"Downloads/MirrorBridge/Android"
ADB=HOME/"Library/Android/sdk/platform-tools/adb"
JAVA=PROJECT/"app/src/main/java/com/mirrorbridge/direct/MainActivity.java"
MAC=BASE/"mirrorbridge_mac.py"
APK=PROJECT/"app/build/outputs/apk/debug/app-debug.apk"

def replace_once(s,old,new):
    if s.count(old)!=1:
        raise RuntimeError("Unexpected source version or fix already installed; no files changed.")
    return s.replace(old,new,1)

def patch_java(s):
    s=replace_once(s,'private boolean multi;','private boolean multi;\n    private int gestureKind; // 0 undecided, 1 scroll, 2 pinch\n    private long scrollAt;')
    s=replace_once(s,'multi=true;span=distance(e);midX=(e.getX(0)+e.getX(1))/2;midY=(e.getY(0)+e.getY(1))/2;return true;',
        'multi=true;gestureKind=0;scrollAt=0;span=distance(e);midX=(e.getX(0)+e.getX(1))/2;midY=(e.getY(0)+e.getY(1))/2;return true;')
    old='''                    if(span>1 && Math.abs(d/span-1)<.025f && zoom<=1.01f && Math.abs(y-midY)>dp(10) && session.controlAllowed){session.sendControl(Session.msg("scroll","x",.5,"y",.5,"dy",y>midY?2:-2));}else if(span>1){float ratio=d/span;float old=zoom;zoom=Math.max(1,Math.min(4,zoom*ratio));
                        float effective=zoom/old;
                        panX=x-screen.getWidth()/2-(midX-screen.getWidth()/2-panX)*effective;
                        panY=y-screen.getHeight()/2-(midY-screen.getHeight()/2-panY)*effective;
                        updateMatrix();}
                    span=d;midX=x;midY=y;'''
    new='''                    if(span<=1){span=d;midX=x;midY=y;return true;}
                    float translation=(float)Math.hypot(x-midX,y-midY);
                    float pinch=Math.abs(d-span)/2f;
                    // Classify once per two-finger gesture, not on every motion event.
                    if(gestureKind==0){
                        if(pinch>=dp(7)&&pinch>translation*1.25f)gestureKind=2;
                        else if(translation>=dp(8)&&translation>=pinch)gestureKind=1;
                        else return true;
                    }
                    if(gestureKind==1){
                        float dx=x-midX,dy=y-midY;
                        long now=SystemClock.elapsedRealtime();
                        if(now-scrollAt>=65&&translation>=dp(8)){
                            int hx=0,vy=0;
                            if(Math.abs(dx)>Math.abs(dy)){
                                hx=(dx>0?1:-1)*Math.max(1,Math.min(8,Math.round(Math.abs(dx)/dp(18))));
                            }else{
                                vy=(dy>0?1:-1)*Math.max(1,Math.min(8,Math.round(Math.abs(dy)/dp(18))));
                            }
                            if(session.controlAllowed)session.sendControl(Session.msg("scroll","x",.5,"y",.5,"dx",hx,"dy",vy));
                            scrollAt=now;midX=x;midY=y;span=d;
                        }
                    }else{
                        float ratio=d/span;float old=zoom;zoom=Math.max(1,Math.min(4,zoom*ratio));
                        float effective=zoom/old;
                        panX=x-screen.getWidth()/2-(midX-screen.getWidth()/2-panX)*effective;
                        panY=y-screen.getHeight()/2-(midY-screen.getHeight()/2-panY)*effective;
                        updateMatrix();span=d;midX=x;midY=y;
                    }'''
    return replace_once(s,old,new)

def patch_mac(s):
    s=replace_once(s,'if t=="scroll":return all(normalized(m.get(k)) for k in ("x","y")) and type(m.get("dy")) is int and -8<=m["dy"]<=8',
        'if t=="scroll":return all(normalized(m.get(k)) for k in ("x","y")) and type(m.get("dy")) is int and -8<=m["dy"]<=8 and type(m.get("dx",0)) is int and -8<=m.get("dx",0)<=8')
    s=replace_once(s,'p.moveTo(*pos(m["x"],m["y"]));p.scroll(m["dy"])',
        'p.moveTo(*pos(m["x"],m["y"]))\n        if m["dy"]:p.scroll(m["dy"])\n        if m.get("dx",0):p.hscroll(m["dx"])')
    compile(s,str(MAC),"exec")
    return s

def main():
    if sys.platform!="darwin":raise RuntimeError("Run on your MacBook.")
    if subprocess.run(["/usr/bin/pgrep","-f","mirrorbridge_mac.py --run"],stdout=subprocess.DEVNULL).returncode==0:
        raise RuntimeError("Quit MirrorBridge with Command+Q first.")
    old={JAVA:JAVA.read_text(),MAC:MAC.read_text()}
    new={JAVA:patch_java(old[JAVA]),MAC:patch_mac(old[MAC])}
    devices=subprocess.check_output([str(ADB),"devices"],text=True)
    serials=[l.split()[0] for l in devices.splitlines()[1:] if l.split()[1:]==["device"]]
    if len(serials)!=1:raise RuntimeError("Connect exactly one authorized Android phone by USB.")
    jdk=Path("/Applications/Android Studio.app/Contents/jbr/Contents/Home")
    if not (jdk/"bin/java").exists():raise RuntimeError("Android Studio's Java installation is missing.")
    backup=Path(tempfile.mkdtemp(prefix="scroll-fix-backup-",dir=BASE))
    for p,s in old.items():(backup/p.name).write_text(s)
    if APK.is_file():shutil.copy2(APK,backup/"previous-build.apk")
    try:
        for p,s in new.items():p.write_text(s)
        subprocess.run(["/bin/bash","./gradlew",":app:assembleDebug"],cwd=PROJECT,env=dict(os.environ,JAVA_HOME=str(jdk),ANDROID_HOME=str(ADB.parent.parent)),check=True)
        if not zipfile.is_zipfile(APK):raise RuntimeError("APK build missing or invalid.")
        result=subprocess.run([str(ADB),"-s",serials[0],"install","-r",str(APK)],check=True,capture_output=True,text=True)
        if "Success" not in result.stdout:raise RuntimeError(result.stdout+result.stderr)
    except BaseException:
        for p,s in old.items():p.write_text(s)
        print("Original source restored; backup:",backup)
        raise
    print("Scroll fix installed. Pairing, password and startup settings preserved.")
    print("Backup:",backup)
    subprocess.run(["/usr/bin/open",str(HOME/"Applications/MirrorBridge.app")])
if __name__=="__main__":
    try:main()
    except (Exception,KeyboardInterrupt) as e:sys.exit("MirrorBridge: "+str(e))
