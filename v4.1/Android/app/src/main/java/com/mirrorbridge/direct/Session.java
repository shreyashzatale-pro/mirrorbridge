package com.mirrorbridge.direct;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import org.json.JSONObject;
import java.io.*;
import java.net.*;
import java.security.*;
import java.security.cert.X509Certificate;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicReference;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import javax.net.ssl.*;

final class Session {
    static final int MAX = 800000;
    static final Handler MAIN = new Handler(Looper.getMainLooper());
    static volatile Session instance;
    interface Listener { void changed(); void frame(byte[] b); }
    static Session get(Context c) {
        if(instance == null) synchronized(Session.class) {
            if(instance == null) instance = new Session(c.getApplicationContext());
        }
        return instance;
    }
    private final Context context;
    private volatile Connection current;
    volatile Listener listener;
    volatile String status = "Disconnected";
    volatile boolean connected, viewAllowed, controlAllowed, viewing;
    volatile boolean phoneSharing;
    private int generation;
    synchronized boolean isBusy(){return current!=null||status.startsWith("Reconnecting");}
    static final String PREF="mirrorbridge_pair";
    private Session(Context c){ context=c; }
    void notifyUI(){ MAIN.post(()->{Listener l=listener;if(l!=null)l.changed();}); }
    static JSONObject msg(String type,Object... pairs){
        JSONObject j=new JSONObject();
        try {j.put("type",type);for(int i=0;i<pairs.length;i+=2)j.put((String)pairs[i],pairs[i+1]);}
        catch(Exception e){throw new IllegalArgumentException(e);}
        return j;
    }
    static byte[] unhex(String s,int count){
        if(s.length()!=count*2||!s.matches("[0-9a-fA-F]+"))throw new IllegalArgumentException("Invalid pairing code");
        byte[] b=new byte[count];for(int i=0;i<count;i++)b[i]=(byte)Integer.parseInt(s.substring(i*2,i*2+2),16);return b;
    }
    static String hex(byte[] b){StringBuilder s=new StringBuilder();for(byte v:b)s.append(String.format(java.util.Locale.ROOT,"%02x",v&255));return s.toString();}
    static byte[] packet(int kind,byte[] data)throws IOException{
        if(data.length+1>MAX)throw new IOException("Packet too large");
        ByteArrayOutputStream out=new ByteArrayOutputStream();DataOutputStream d=new DataOutputStream(out);
        d.writeInt(data.length+1);d.writeByte(kind);d.write(data);return out.toByteArray();
    }
    static byte[] read(DataInputStream d)throws IOException{
        int n=d.readInt();if(n<1||n>MAX)throw new IOException("Invalid packet");byte[] b=new byte[n];d.readFully(b);return b;
    }
    static JSONObject json(byte[] b)throws Exception{
        if(b.length>8193||b[0]!='J')throw new IOException("Invalid message");
        return new JSONObject(new String(b,1,b.length-1,java.nio.charset.StandardCharsets.UTF_8));
    }
    static byte[] encode(JSONObject j)throws IOException{return packet('J',j.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8));}
    synchronized void connect(String code,String pass,String pin,boolean auto){
        if(isBusy())return;
        generation++;
        begin(code,pass,pin,auto,0);
    }
    private void begin(String code,String pass,String pin,boolean auto,int attempts){
        Connection c=new Connection(code.trim(),pass,pin,auto,attempts);current=c;status="Connecting securely…";notifyUI();
        new Thread(c,"MirrorBridge connection").start();
    }
    synchronized void disconnect(){
        generation++;Connection c=current;if(c!=null){c.manual=true;c.close();}
        if(c==null){status="Disconnected";notifyUI();}
    }
    synchronized void ended(Connection c,String message,boolean transientFailure){
        if(current!=c)return;
        current=null;connected=false;viewAllowed=false;controlAllowed=false;viewing=false;phoneSharing=false;status=message;
        context.stopService(new android.content.Intent(context,ShareService.class));
        if(transientFailure&&c.auto&&!c.manual&&(c.approved||c.attempts>0)&&c.attempts<3&&listener!=null&&c.password!=null){
            final int g=generation;final String code=c.established!=null?c.established:c.code,pass=c.password;
            status="Reconnecting… "+(c.attempts+1)+"/3";
            MAIN.postDelayed(()->{synchronized(Session.this){
                if(generation==g&&current==null&&listener!=null)begin(code,pass,"",true,c.attempts+1);
                else if(generation==g&&current==null){status="Disconnected";notifyUI();}
            }},2000L*(c.attempts+1));
        }
        notifyUI();
    }
    boolean send(JSONObject j){
        Connection c=current;
        if(c==null||!connected)return false;
        try{if(!c.messages.offer(encode(j))){c.close();return false;}return true;}
        catch(Exception e){c.close();return false;}
    }
    void setView(boolean enabled){
        viewing=enabled&&connected&&viewAllowed;
        if(!viewing){Connection c=current;if(c!=null)c.pointer.set(null);}
        send(msg("view_mac","enabled",viewing));notifyUI();
    }
    void sendControl(JSONObject j){
        Connection c=current;
        if(c==null||!connected||!viewing||!controlAllowed)return;
        if(j.optString("type").equals("move")){
            try{c.pointer.set(encode(j));}catch(IOException ignored){}return;
        }
        c.pointer.set(null);send(j);
    }
    void share(boolean on,boolean ctrl){
        phoneSharing=on&&connected;send(msg("phone_share","enabled",phoneSharing,"control",phoneSharing&&ctrl));
        if(!phoneSharing){Connection c=current;if(c!=null)c.latest.set(null);}
        notifyUI();
    }
    void sendFrame(byte[] data){Connection c=current;if(c==null||!connected||!phoneSharing||data.length>=MAX)return;
        try{c.latest.set(packet('F',data));}catch(IOException ignored){}
    }
    private final class Connection implements Runnable{
        final String code,pairPin;String password,established;
        final boolean auto;final int attempts;volatile boolean approved,manual;
        final ArrayBlockingQueue<byte[]> messages=new ArrayBlockingQueue<>(64);
        final AtomicReference<byte[]> latest=new AtomicReference<>(), incoming=new AtomicReference<>(), pointer=new AtomicReference<>();
        volatile boolean closed; volatile Socket socket;
        volatile long lastControl;
        Connection(String c,String p,String pin,boolean a,int n){code=c;password=p;pairPin=pin;auto=a;attempts=n;}
        void close(){closed=true;try{if(socket!=null)socket.close();}catch(IOException ignored){}}
        public void run(){
            String end="Disconnected";boolean transientFailure=false;
            try{
                String[] p=code.split("\\|",-1);
                if(p.length!=5||!(p[0].equals("MB1")||p[0].equals("MB2"))||!p[2].equals("8767")||(!p[1].equals("127.0.0.1")&&(!p[1].matches("[0-9a-fA-F:]+")||!p[1].contains(":"))))throw new IOException("Invalid pairing code");
                boolean pairing=p[0].equals("MB2");
                if(pairing&&!pairPin.matches("[0-9]{8}"))throw new IOException("Enter the eight-digit pairing code");
                byte[] pin=unhex(p[3],32), secret=unhex(p[4],32);
                InetAddress host=InetAddress.getByName(p[1]);
                if(!p[1].equals("127.0.0.1")&&(!(host instanceof Inet6Address)||host.isLoopbackAddress()||host.isLinkLocalAddress()||host.isAnyLocalAddress()||host.isMulticastAddress()))throw new IOException("Invalid IPv6 address");
                SSLContext tls=SSLContext.getInstance("TLS");
                tls.init(null,new TrustManager[]{new X509TrustManager(){
                    public X509Certificate[] getAcceptedIssuers(){return new X509Certificate[0];}
                    public void checkClientTrusted(X509Certificate[] c,String a)throws java.security.cert.CertificateException{throw new java.security.cert.CertificateException("Not a client trust manager");}
                    public void checkServerTrusted(X509Certificate[] c,String a)throws java.security.cert.CertificateException{
                        if(c==null||c.length<1)throw new java.security.cert.CertificateException("Missing peer certificate");
                        try{c[0].checkValidity();if(!MessageDigest.isEqual(pin,MessageDigest.getInstance("SHA-256").digest(c[0].getEncoded())))throw new java.security.cert.CertificateException("Mac certificate pin changed");}
                        catch(GeneralSecurityException e){throw new java.security.cert.CertificateException("Mac identity verification failed",e);}
                    }
                }},new SecureRandom());
                Socket raw=new Socket();socket=raw;raw.connect(new InetSocketAddress(host,8767),10000);raw.setSoTimeout(12000);raw.setTcpNoDelay(true);
                SSLSocket ssl=(SSLSocket)tls.getSocketFactory().createSocket(raw,"mirrorbridge.invalid",8767,true);socket=ssl;
                ssl.setEnabledProtocols(java.util.Arrays.stream(ssl.getSupportedProtocols()).filter(x->x.equals("TLSv1.2")||x.equals("TLSv1.3")).toArray(String[]::new));ssl.startHandshake();
                if(closed)throw new IOException("Stopped");
                DataInputStream in=new DataInputStream(new BufferedInputStream(ssl.getInputStream()));
                DataOutputStream out=new DataOutputStream(new BufferedOutputStream(ssl.getOutputStream()));
                JSONObject challenge=json(read(in));
                if(!challenge.optString("type").equals("challenge"))throw new IOException("Invalid challenge");
                if(pairing){
                    out.write(encode(msg("pair","code",pairPin,"token",p[4],"password",password)));
                }else{
                    Mac mac=Mac.getInstance("HmacSHA256");mac.init(new SecretKeySpec(secret,"HmacSHA256"));
                    out.write(encode(msg("login","proof",hex(mac.doFinal(unhex(challenge.getString("nonce"),32))),"password",password)));
                }
                out.flush();if(!auto)password=null;
                ssl.setSoTimeout(50000);status="Waiting for Mac approval…";notifyUI();
                JSONObject approval=json(read(in));if(!approval.optString("type").equals("approved"))throw new IOException(approval.optString("message","Approval denied"));
                if(closed)throw new IOException("Stopped");
                if(pairing){
                    String newSecret=approval.getString("pair_secret");unhex(newSecret,32);
                    established="MB1|"+p[1]+"|8767|"+p[3]+"|"+newSecret;
                }else established=code;
                android.content.SharedPreferences prefs=context.getSharedPreferences(PREF,Context.MODE_PRIVATE);
                android.content.SharedPreferences.Editor editor=prefs.edit().putString("code",established);
                if(pairing||!p[3].equalsIgnoreCase(prefs.getString("network_pin","")))editor.remove("network_host").remove("network_pin");
                if(!p[1].equals("127.0.0.1"))editor.putString("network_host",p[1]).putString("network_pin",p[3]);
                editor.apply();
                approved=true;
                viewAllowed=approval.optBoolean("view");controlAllowed=approval.optBoolean("control");connected=true;status="Connected · verified Mac identity";notifyUI();
                ssl.setSoTimeout(18000);
                Thread writer=new Thread(()->{
                    long ping=0;
                    try{while(!closed){
                        byte[] data=messages.poll(8,TimeUnit.MILLISECONDS);
                        if(data!=null){out.write(data);out.flush();}
                        data=pointer.getAndSet(null);if(data!=null&&viewing&&controlAllowed){out.write(data);out.flush();}
                        if(SystemClock.elapsedRealtime()-ping>3000){out.write(encode(msg("ping")));out.flush();ping=SystemClock.elapsedRealtime();}
                        data=latest.getAndSet(null);
                        if(data!=null&&phoneSharing){out.write(data);out.flush();}
                    }}catch(Exception e){close();}
                },"MirrorBridge sender");writer.setDaemon(true);writer.start();
                while(!closed){
                    byte[] data=read(in);
                    if(data[0]=='F'){
                        if(viewing&&viewAllowed){
                            byte[] b=java.util.Arrays.copyOfRange(data,1,data.length);
                            if(incoming.getAndSet(b)==null)MAIN.post(()->{byte[] f=incoming.getAndSet(null);Listener l=listener;if(f!=null&&l!=null&&current==this&&viewing&&viewAllowed)l.frame(f);});
                        }
                        continue;
                    }
                    JSONObject j=json(data);String t=j.optString("type");
                    if(t.equals("ping"))continue;
                    if(t.equals("stop")){manual=true;break;}
                    if(t.equals("mac_permissions")){viewAllowed=j.optBoolean("view");controlAllowed=j.optBoolean("control");if(!viewAllowed)viewing=false;notifyUI();}
                    else if(t.equals("error")){status=j.optString("message","Mac error");notifyUI();}
                    else if(ShareService.canControl(context)&&SystemClock.elapsedRealtime()-lastControl>90){
                        lastControl=SystemClock.elapsedRealtime();BridgeAccess.dispatch(j);
                    }
                }
            }catch(Exception e){
                transientFailure=(e instanceof SocketException||e instanceof SocketTimeoutException||e instanceof EOFException);
                if(!manual)end="Disconnected: "+(e.getMessage()==null?"connection failed":e.getMessage());
            }
            finally{close();ended(this,end,transientFailure);password=null;}
        }
    }
}
