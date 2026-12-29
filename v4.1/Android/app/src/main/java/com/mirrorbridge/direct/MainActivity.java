package com.mirrorbridge.direct;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.*;
import android.media.projection.MediaProjectionManager;
import android.os.*;
import android.provider.Settings;
import android.text.InputType;
import android.view.*;
import android.widget.*;
import org.json.JSONObject;
import com.google.zxing.integration.android.IntentIntegrator;
import com.google.zxing.integration.android.IntentResult;

public final class MainActivity extends Activity implements Session.Listener {
    private Session session;
    private EditText pin,password,text;
    private String pairingCode="";
    private TextView device;
    private CheckBox reconnect;
    private Button scan,forget,paste,full,destination;
    private LinearLayout body,preview,root;
    private FrameLayout expanded;
    private Button floating;
    private ScrollView scroll;
    private boolean fullscreen;
    private boolean doubleNext,dragMode;
    private float zoom=1,panX=0,panY=0,span=0,midX=0,midY=0;
    private long lastMove;
    private boolean moved;
    private int phoneProfile=1; private int profile=1; private float sensitivity=1f; private float cursorX,cursorY,prevX,prevY;
    private long downAt;
    private boolean multi;
    
    private TextView status;
    private Button connect,disconnect,view,share,stopShare;
    private CheckBox control;
    private ImageView screen;
    private Bitmap bitmap;
    private float startX,startY;
    private boolean touching;
    private boolean shareControl;
    private int dp(float d){return (int)(d*getResources().getDisplayMetrics().density+.5f);}
    private TextView label(String s,int size){TextView v=new TextView(this);v.setText(s);v.setTextSize(size);v.setTextColor(0xffe5eef6);return v;}
    private android.graphics.drawable.GradientDrawable panel(int c){android.graphics.drawable.GradientDrawable d=new android.graphics.drawable.GradientDrawable();d.setColor(c);d.setCornerRadius(dp(14));d.setStroke(dp(1),0xff29435a);return d;}
    private Button button(String s,Runnable r){Button b=new Button(this);b.setAllCaps(false);b.setText(s);b.setTextColor(0xffd8f5ff);b.setBackground(new android.graphics.drawable.RippleDrawable(android.content.res.ColorStateList.valueOf(0x4455e6dc),panel(0xff18344b),null));b.setMinHeight(dp(48));b.setOnClickListener(v->{v.animate().scaleX(.97f).scaleY(.97f).setDuration(80).withEndAction(()->v.animate().scaleX(1).scaleY(1).setDuration(120).start()).start();r.run();});return b;}
    private LinearLayout row(){LinearLayout l=new LinearLayout(this);l.setOrientation(LinearLayout.HORIZONTAL);l.setPadding(0,dp(4),0,dp(4));return l;}
    private void space(LinearLayout l,int size){View v=new View(this);l.addView(v,new LinearLayout.LayoutParams(1,dp(size)));}
    private void heading(LinearLayout l,String title){TextView t=label(title,18);t.setTypeface(null,Typeface.BOLD);t.setPadding(0,dp(15),0,dp(6));l.addView(t);}
    private EditText field(String hint,int type){EditText e=new EditText(this);e.setHint(hint);e.setInputType(type);e.setSingleLine(true);e.setTextColor(0xffe4f0f8);e.setHintTextColor(0xff91a9ba);e.setPadding(dp(14),dp(10),dp(14),dp(10));e.setBackground(panel(0xff152638));return e;}
    private void scanCode(){
        if(session.isBusy()||session.connected)return;
        if(checkSelfPermission(Manifest.permission.CAMERA)!=PackageManager.PERMISSION_GRANTED){
            requestPermissions(new String[]{Manifest.permission.CAMERA},52);return;
        }
        try{
            new IntentIntegrator(this).setDesiredBarcodeFormats(IntentIntegrator.QR_CODE).setPrompt("Scan the MirrorBridge QR shown on your Mac").setBeepEnabled(false).setOrientationLocked(true).initiateScan();
        }catch(RuntimeException ex){status.setText("Scanner unavailable. Use Manual instead.");}
    }
    private void usePayload(String value){
        if(session.isBusy()||session.connected)return;
        try{
            String[] p=value.trim().split("\\|",-1);
            if(p.length<4||(!p[1].equals("127.0.0.1")&&(!p[1].matches("[0-9a-fA-F:]+")||!p[1].contains(":")))||!p[2].equals("8767"))throw new IllegalArgumentException();
            Session.unhex(p[3],32);
            if(p[0].equals("MBA")&&p.length==4){
                String[] saved=savedCode().split("\\|",-1);
                if(saved.length!=5||!saved[0].equals("MB1")||!saved[3].equalsIgnoreCase(p[3]))throw new IllegalArgumentException("This QR is not from your saved Mac.");
                pairingCode="MB1|"+p[1]+"|8767|"+saved[3]+"|"+saved[4];
                status.setText("Address selected — saved after a verified connection");
            }else if(p.length==5&&(p[0].equals("MB2")||p[0].equals("MB1"))){
                Session.unhex(p[4],32);pairingCode=value.trim();pin.setText("");status.setText(p[0].equals("MB2")?"QR scanned. Enter the Mac’s eight-digit code and password.":"Pairing details loaded. Enter password.");
            }else throw new IllegalArgumentException();
            showDevice();
        }catch(Exception e){status.setText(e.getMessage()==null?"Invalid MirrorBridge QR":e.getMessage());}
    }
    private String savedCode(){return getSharedPreferences(Session.PREF,MODE_PRIVATE).getString("code",getPreferences(MODE_PRIVATE).getString("pair",""));}
    private android.content.SharedPreferences pairPrefs(){return getSharedPreferences(Session.PREF,MODE_PRIVATE);}
    private void chooseAddress(String host){
        if(session.isBusy())return;
        String[] saved=savedCode().split("\\|",-1);
        if(saved.length!=5||!saved[0].equals("MB1")){status.setText("Pair your Mac first");return;}
        try{
            host=host.trim();
            if(host.startsWith("[")&&host.endsWith("]"))host=host.substring(1,host.length()-1);
            if(!host.equals("127.0.0.1")){
                if(!host.matches("[0-9a-fA-F:]+")||!host.contains(":"))throw new IllegalArgumentException();
                java.net.InetAddress parsed=java.net.InetAddress.getByName(host);
                if(!(parsed instanceof java.net.Inet6Address)||parsed.isLoopbackAddress()||parsed.isLinkLocalAddress()||parsed.isAnyLocalAddress()||parsed.isMulticastAddress())throw new IllegalArgumentException();
            }
            pairingCode="MB1|"+host+"|8767|"+saved[3]+"|"+saved[4];
            showDevice();status.setText("Destination selected. Enter your password.");
        }catch(Exception ex){status.setText("Enter the numeric IPv6 address shown by your Mac.");}
    }
    private void chooseDestination(){
        if(session.isBusy())return;
        String[] saved=savedCode().split("\\|",-1);
        if(saved.length!=5||!saved[0].equals("MB1")){status.setText("Scan your Mac pairing QR first");return;}
        String previous=pairPrefs().getString("network_host","");
        if(!saved[3].equalsIgnoreCase(pairPrefs().getString("network_pin","")))previous="";
        if(previous.isEmpty()&&!saved[1].equals("127.0.0.1"))previous=saved[1];
        final String network=previous;
        new AlertDialog.Builder(this).setTitle("Connect to saved Mac").setItems(new String[]{"USB (offline)","Saved IPv6 address","Enter new IPv6 address"},(dialog,i)->{
            if(i==0){chooseAddress("127.0.0.1");return;}
            if(i==1&&!network.isEmpty()){chooseAddress(network);return;}
            EditText e=field("IPv6 address only",InputType.TYPE_CLASS_TEXT);
            e.setText(network);
            new AlertDialog.Builder(this).setTitle("Update address").setView(e).setPositiveButton("Use",(d,w)->chooseAddress(e.getText().toString())).setNegativeButton("Cancel",null).show();
        }).setNegativeButton("Cancel",null).show();
    }
    private void showDevice(){
        boolean pending=pairingCode.startsWith("MB2|");
        String[] fields=pairingCode.split("\\|",-1);
        device.setText(pending?"New Mac • awaiting PIN":fields.length==5&&fields[0].equals("MB1")?"Saved Mac • "+(fields[1].equals("127.0.0.1")?"USB (offline)":"Direct IPv6"):"No Mac paired");
        pin.setVisibility(pending?View.VISIBLE:View.GONE);
    }
    private void pasteDetails(){
        EditText e=field("Private QR details",InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);
        new AlertDialog.Builder(this).setTitle("Manual pairing").setView(e).setPositiveButton("Use",(d,w)->usePayload(e.getText().toString())).setNegativeButton("Cancel",null).show();
    }
    private void performance(){
        String[] modes={"Battery saver • 640px / 4 FPS","Balanced • 1000px / 8 FPS","Sharp • 1600px / 12 FPS"};
        new AlertDialog.Builder(this).setTitle("Mac streaming quality (target)").setSingleChoiceItems(modes,profile,(d,i)->{profile=i;pairPrefs().edit().putInt("profile",i).apply();session.send(Session.msg("quality","profile",i));d.dismiss();}).setNegativeButton("Cancel",null).show();
    }
    private void phoneQuality(){
        String[] modes={"Battery saver • 640px / 4 FPS","Balanced • 1000px / 8 FPS","Sharp • 1450px / 12 FPS"};
        new AlertDialog.Builder(this).setTitle("Phone sharing quality (next share)").setSingleChoiceItems(modes,phoneProfile,(d,i)->{phoneProfile=i;pairPrefs().edit().putInt("phone_profile",i).apply();d.dismiss();}).setNegativeButton("Cancel",null).show();
    }
    private void sensitivityMenu(){String[] names={"0.5×","1× direct touch","2×","4×"};float[] values={.5f,1f,2f,4f};new AlertDialog.Builder(this).setTitle("Pointer sensitivity").setItems(names,(d,i)->{sensitivity=values[i];pairPrefs().edit().putFloat("sensitivity",sensitivity).apply();}).show();}
    private void showViewerMenu(){
        String[] options={"Fit screen","Zoom +","Zoom −",dragMode?"Switch to cursor":"Switch to drag","Double click next","Scroll up","Scroll down","Keyboard","Exit full screen","Stop viewing","Disconnect","Graphics quality","Pointer sensitivity"};
        new AlertDialog.Builder(this).setTitle("Viewer controls").setItems(options,(d,i)->{
            switch(i){
                case 0:zoom=1;panX=panY=0;updateMatrix();break;
                case 1:zoom=Math.min(4,zoom+.5f);updateMatrix();break;
                case 2:zoom=Math.max(1,zoom-.5f);updateMatrix();break;
                case 3:dragMode=!dragMode;break;
                case 4:doubleNext=true;break;
                case 5:session.sendControl(Session.msg("scroll","x",.5,"y",.5,"dy",3));break;
                case 6:session.sendControl(Session.msg("scroll","x",.5,"y",.5,"dy",-3));break;
                case 7:EditText entry=field("Type on Mac",InputType.TYPE_CLASS_TEXT);new AlertDialog.Builder(this).setTitle("Keyboard").setView(entry).setPositiveButton("Send",(dialog,w)->{String t=entry.getText().toString();if(t.length()<=240)session.sendControl(Session.msg("text","text",t));}).setNegativeButton("Cancel",null).show();break;
                case 8:setFull(false);break;
                case 9:session.setView(false);setFull(false);break;
                case 10:session.disconnect();setFull(false);break;
                case 11:performance();break;case 12:sensitivityMenu();break;
            }
        }).show();
    }
    private void setFull(boolean value){
        if(value==fullscreen)return;
        fullscreen=value;zoom=1;panX=panY=0;
        ((android.view.ViewGroup)screen.getParent()).removeView(screen);
        if(value){
            scroll.setVisibility(View.GONE);expanded.setVisibility(View.VISIBLE);
            expanded.addView(screen,0,new FrameLayout.LayoutParams(-1,-1));
            getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN|View.SYSTEM_UI_FLAG_HIDE_NAVIGATION|View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
            setRequestedOrientation(android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE);
        }else{
            expanded.setVisibility(View.GONE);scroll.setVisibility(View.VISIBLE);
            preview.addView(screen,0,new LinearLayout.LayoutParams(-1,dp(250)));
            getWindow().getDecorView().setSystemUiVisibility(0);
            setRequestedOrientation(android.content.pm.ActivityInfo.SCREEN_ORIENTATION_PORTRAIT);
        }
    }
    private void add(LinearLayout l,View v){LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(0,-2,1);p.setMargins(dp(3),0,dp(3),0);l.addView(v,p);}
    @Override public void onCreate(Bundle state){
        super.onCreate(state);session=Session.get(this);profile=Math.max(0,Math.min(2,pairPrefs().getInt("profile",1)));sensitivity=pairPrefs().getFloat("sensitivity",1f);phoneProfile=Math.max(0,Math.min(2,pairPrefs().getInt("phone_profile",1)));
        getWindow().setStatusBarColor(0xff081321);getWindow().setNavigationBarColor(0xff081321);
        root=new LinearLayout(this);root.setOrientation(LinearLayout.VERTICAL);root.setBackgroundColor(0xff081321);
        scroll=new ScrollView(this);scroll.setFillViewport(true);root.addView(scroll,new LinearLayout.LayoutParams(-1,-1));
        body=new LinearLayout(this);body.setOrientation(LinearLayout.VERTICAL);body.setPadding(dp(18),dp(16),dp(18),dp(22));scroll.addView(body);
        TextView title=label("MirrorBridge 4.1",32);title.setTypeface(null,Typeface.BOLD);title.setTextColor(0xff65e8d4);body.addView(title);title.setAlpha(0f);title.setTranslationY(dp(8));title.animate().alpha(1f).translationY(0).setDuration(350).start();
        TextView sub=label("Private • USB or IPv6",13);sub.setTextColor(0xff91b7c7);body.addView(sub);
        space(body,13);
        status=label("Disconnected",15);status.setBackground(panel(0xff152638));status.setPadding(dp(14),dp(12),dp(14),dp(12));body.addView(status);
        heading(body,"Your Mac");
        device=label("No Mac paired",16);device.setTextColor(0xff65e8d4);body.addView(device);
        LinearLayout pairing=row();scan=button("Scan QR",()->scanCode());paste=button("Manual",()->pasteDetails());add(pairing,scan);destination=button("Connection",()->chooseDestination());add(pairing,destination);body.addView(pairing);
        pin=field("8-digit pairing code",InputType.TYPE_CLASS_NUMBER|InputType.TYPE_NUMBER_VARIATION_PASSWORD);pin.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(8)});body.addView(pin);
        space(body,7);password=field("Your MirrorBridge password",InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);body.addView(password);
        reconnect=new CheckBox(this);reconnect.setText("Auto reconnect");reconnect.setTextColor(0xff9db7c8);body.addView(reconnect);
        LinearLayout connection=row();
        connect=button("Connect",()->{
            String code=pairingCode,p=password.getText().toString(),digits=pin.getText().toString();
            if(code.isEmpty()||p.length()<8||p.length()>64||code.startsWith("MB2|")&&!digits.matches("[0-9]{8}")){status.setText("Scan your Mac QR, then enter the required code and password.");return;}
            password.setText("");session.connect(code,p,digits,reconnect.isChecked());
        });
        connect.setBackground(panel(0xff12675e));disconnect=button("Disconnect",()->session.disconnect());add(connection,connect);add(connection,disconnect);body.addView(connection);
        forget=button("Forget Mac",()->{session.disconnect();pairingCode="";getPreferences(MODE_PRIVATE).edit().remove("pair").apply();getSharedPreferences(Session.PREF,MODE_PRIVATE).edit().remove("code").remove("network_host").remove("network_pin").apply();showDevice();});body.addView(forget);
        pairingCode=savedCode();showDevice();
        heading(body,"Mac screen");
        view=button("View Mac",()->{if(session.viewing){session.setView(false);return;}if(session.phoneSharing){stopService(new Intent(this,ShareService.class));}session.setView(true);session.send(Session.msg("quality","profile",profile));});body.addView(view);
        body.addView(button("Settings",()->new AlertDialog.Builder(this).setTitle("Settings").setItems(new String[]{"Mac graphics quality","Phone graphics quality","Pointer sensitivity","Manual pairing"},(dialog,i)->{if(i==0)performance();else if(i==1)phoneQuality();else if(i==2)sensitivityMenu();else pasteDetails();}).show()));
        screen=new ImageView(this);screen.setBackground(panel(0xff101f32));screen.setScaleType(ImageView.ScaleType.MATRIX);screen.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob)->updateMatrix());
        preview=new LinearLayout(this);preview.setOrientation(LinearLayout.VERTICAL);body.addView(preview);
        preview.addView(screen,new LinearLayout.LayoutParams(-1,dp(250)));
        full=button("Full screen",()->setFull(true));body.addView(full);
        expanded=new FrameLayout(this);expanded.setBackgroundColor(0xff000000);expanded.setVisibility(View.GONE);
        root.addView(expanded,new LinearLayout.LayoutParams(-1,-1));
        floating=button("⋯",()->showViewerMenu());floating.setContentDescription("Viewer controls and disconnect");
        FrameLayout.LayoutParams floatParams=new FrameLayout.LayoutParams(dp(48),dp(48),Gravity.TOP|Gravity.RIGHT);floatParams.setMargins(0,dp(8),dp(8),0);expanded.addView(floating,floatParams);
        screen.setOnTouchListener((v,event)->touch(event));
        LinearLayout actions=row();add(actions,button("Double click next",()->{doubleNext=true;status.setText("Tap the Mac screen to double-click");}));add(actions,button("Scroll up",()->session.sendControl(Session.msg("scroll","x",.5,"y",.5,"dy",3))));add(actions,button("Scroll down",()->session.sendControl(Session.msg("scroll","x",.5,"y",.5,"dy",-3))));
        LinearLayout previewZoom=row();add(previewZoom,button("Fit",()->{zoom=1;panX=panY=0;updateMatrix();}));add(previewZoom,button("Zoom +",()->{zoom=Math.min(4,zoom+.5f);updateMatrix();}));add(previewZoom,button("Zoom −",()->{zoom=Math.max(1,zoom-.5f);updateMatrix();}));
        LinearLayout keys=row();for(String k:new String[]{"esc","left","right","enter"})add(keys,button(k,()->session.sendControl(Session.msg("key","key",k.equals("esc")?"escape":k))));
        text=field("Type text on Mac",InputType.TYPE_CLASS_TEXT);
        
        heading(body,"Phone screen");
        control=new CheckBox(this);control.setText("Allow paired Mac to control my phone");body.addView(control);control.setOnCheckedChangeListener((b,checked)->{if(checked&&BridgeAccess.active==null){b.setChecked(false);new AlertDialog.Builder(this).setTitle("Enable remote touch").setMessage("In Accessibility settings, enable MirrorBridge remote touch. Return here and select this permission. Remote touch only works during visible screen sharing.").setPositiveButton("Open Settings",(d,w)->startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))).setNegativeButton("Cancel",null).show();}});
        body.addView(button("Open Accessibility settings",()->startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))));
        share=button("Start phone screen sharing",()->{
            if(!session.connected)return;
            if(control.isChecked()&&BridgeAccess.active==null){status.setText("Enable MirrorBridge remote touch first, or uncheck control.");return;}
            shareControl=control.isChecked();
            if(Build.VERSION.SDK_INT>=33&&checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)!=PackageManager.PERMISSION_GRANTED){requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS},51);return;}
            requestCapture();
        });
        stopShare=button("Stop phone sharing",()->stopService(new Intent(this,ShareService.class)));
        body.addView(share);body.addView(stopShare);
        TextView note=label("Use only with your own devices. Screen sharing stops on lock, rotation or disconnect. Your phone may ask permission each session.",13);note.setTextColor(0xffa6bdc8);body.addView(note);
        setContentView(root);changed();
    }
    private void requestCapture(){
        if(session.connected){if(session.viewing)session.setView(false);startActivityForResult(getSystemService(MediaProjectionManager.class).createScreenCaptureIntent(),50);}
    }
    @Override public void onRequestPermissionsResult(int request,String[] permissions,int[] results){
        super.onRequestPermissionsResult(request,permissions,results);
        if(request==52){if(results.length>0&&results[0]==PackageManager.PERMISSION_GRANTED)scanCode();else status.setText("Allow Camera access to scan your Mac QR.");return;}
        if(request==51&&results.length>0&&results[0]==PackageManager.PERMISSION_GRANTED)requestCapture();
        else if(request==51)status.setText("Allow notifications so screen sharing has a visible Stop control.");
    }
    @Override protected void onActivityResult(int req,int result,Intent data){
        super.onActivityResult(req,result,data);
        IntentResult scanResult=IntentIntegrator.parseActivityResult(req,result,data);
        if(scanResult!=null){if(scanResult.getContents()!=null)usePayload(scanResult.getContents());return;}
        if(req==50&&result==RESULT_OK&&data!=null&&session.connected){
            Intent i=new Intent(this,ShareService.class);i.putExtra("result",data);i.putExtra("control",shareControl);i.putExtra("profile",phoneProfile);startForegroundService(i);
        }
    }
    @Override protected void onResume(){super.onResume();session.listener=this;changed();}
    @Override protected void onPause(){if(session.listener==this)session.listener=null;super.onPause();}
    @Override protected void onDestroy(){if(session.listener==this)session.listener=null;clearScreen();super.onDestroy();}
    @Override public void onBackPressed(){if(fullscreen)setFull(false);else super.onBackPressed();}
    private void clearScreen(){if(screen!=null)screen.setImageDrawable(null);if(bitmap!=null){bitmap.recycle();bitmap=null;}touching=false;}
    @Override public void changed(){
        if(status==null)return;
        status.setText(session.status);status.setTextColor(session.connected?0xff55e6dc:0xffa6bdc8);
        boolean busy=session.connected||session.status.startsWith("Connecting")||session.status.startsWith("Waiting")||session.status.startsWith("Reconnecting");
        if(session.connected){pairingCode=savedCode();showDevice();}
        connect.setEnabled(!busy);disconnect.setEnabled(busy);pin.setEnabled(!busy);password.setEnabled(!busy);scan.setEnabled(!busy);paste.setEnabled(!busy);forget.setEnabled(!busy);destination.setEnabled(!busy);reconnect.setEnabled(!busy);
        full.setEnabled(session.viewing&&session.viewAllowed);
        if(session.viewing&&session.viewAllowed)getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        view.setEnabled(session.connected&&session.viewAllowed);view.setText(session.viewing?"Stop viewing Mac":"View Mac");
        share.setEnabled(session.connected&&!session.phoneSharing);stopShare.setEnabled(session.phoneSharing);control.setEnabled(!session.phoneSharing);
        if(!session.viewing||!session.viewAllowed){clearScreen();if(fullscreen)setFull(false);}
    }
    @Override public void frame(byte[] bytes){
        if(!session.viewing||!session.viewAllowed)return;
        BitmapFactory.Options o=new BitmapFactory.Options();o.inJustDecodeBounds=true;BitmapFactory.decodeByteArray(bytes,0,bytes.length,o);
        if(o.outWidth<1||o.outHeight<1||o.outWidth>2048||o.outHeight>2048||!"image/jpeg".equals(o.outMimeType))return;
        o.inJustDecodeBounds=false;Bitmap b=BitmapFactory.decodeByteArray(bytes,0,bytes.length,o);
        if(b!=null){Bitmap old=bitmap;bitmap=b;screen.setImageBitmap(b);updateMatrix();if(old!=null)old.recycle();}
    }
    private void updateMatrix(){
        if(screen==null||bitmap==null||screen.getWidth()<1||screen.getHeight()<1)return;
        float vw=screen.getWidth(),vh=screen.getHeight();
        float scale=Math.min(vw/bitmap.getWidth(),vh/bitmap.getHeight())*zoom;
        float w=bitmap.getWidth()*scale,h=bitmap.getHeight()*scale;
        float maxX=Math.max(0,(w-vw)/2),maxY=Math.max(0,(h-vh)/2);
        panX=Math.max(-maxX,Math.min(maxX,panX));panY=Math.max(-maxY,Math.min(maxY,panY));
        Matrix m=new Matrix();m.setScale(scale,scale);m.postTranslate((vw-w)/2+panX,(vh-h)/2+panY);
        screen.setImageMatrix(m);
    }
    private float[] point(MotionEvent e){
        if(bitmap==null)return null;
        Matrix inv=new Matrix();if(!screen.getImageMatrix().invert(inv))return null;
        float[] p={e.getX(),e.getY()};inv.mapPoints(p);p[0]/=bitmap.getWidth();p[1]/=bitmap.getHeight();
        if(p[0]<0||p[0]>1||p[1]<0||p[1]>1)return null;return p;
    }
    private float distance(MotionEvent e){return (float)Math.hypot(e.getX(0)-e.getX(1),e.getY(0)-e.getY(1));}
    private boolean touch(MotionEvent e){
        if(!session.viewing||bitmap==null)return false;
        float[] p=point(e);
        switch(e.getActionMasked()){
            case MotionEvent.ACTION_DOWN:
                if(p==null)return false;
                screen.getParent().requestDisallowInterceptTouchEvent(true);touching=true;multi=false;moved=false;downAt=SystemClock.elapsedRealtime();startX=p[0];startY=p[1];cursorX=prevX=p[0];cursorY=prevY=p[1];return true;
            case MotionEvent.ACTION_POINTER_DOWN:
                multi=true;span=distance(e);midX=(e.getX(0)+e.getX(1))/2;midY=(e.getY(0)+e.getY(1))/2;return true;
            case MotionEvent.ACTION_MOVE:
                if(multi&&e.getPointerCount()>1){
                    float d=distance(e),x=(e.getX(0)+e.getX(1))/2,y=(e.getY(0)+e.getY(1))/2;
                    if(span>1 && Math.abs(d/span-1)<.025f && zoom<=1.01f && Math.abs(y-midY)>dp(10) && session.controlAllowed){session.sendControl(Session.msg("scroll","x",.5,"y",.5,"dy",y>midY?2:-2));}else if(span>1){float ratio=d/span;float old=zoom;zoom=Math.max(1,Math.min(4,zoom*ratio));
                        float effective=zoom/old;
                        panX=x-screen.getWidth()/2-(midX-screen.getWidth()/2-panX)*effective;
                        panY=y-screen.getHeight()/2-(midY-screen.getHeight()/2-panY)*effective;
                        updateMatrix();}
                    span=d;midX=x;midY=y;
                }else if(!multi&&touching&&p!=null&&session.controlAllowed&&!dragMode){
                    long now=SystemClock.elapsedRealtime();
                    if(Math.abs(p[0]-startX)+Math.abs(p[1]-startY)>.012)moved=true;
                    cursorX=Math.max(0,Math.min(1,cursorX+(p[0]-prevX)*sensitivity));cursorY=Math.max(0,Math.min(1,cursorY+(p[1]-prevY)*sensitivity));prevX=p[0];prevY=p[1];
                    if(moved&&now-lastMove>=12){lastMove=now;session.sendControl(Session.msg("move","x",cursorX,"y",cursorY));}
                }return touching;
            case MotionEvent.ACTION_UP:
                if(touching&&!multi&&p!=null&&session.controlAllowed){
                    long now=SystemClock.elapsedRealtime();
                    boolean tap=!moved&&Math.abs(p[0]-startX)+Math.abs(p[1]-startY)<.015;
                    if(tap)session.sendControl(Session.msg(now-downAt>550?"right":doubleNext?"double":"tap","x",p[0],"y",p[1]));
                    else if(dragMode)session.sendControl(Session.msg("swipe","x",startX,"y",startY,"toX",p[0],"toY",p[1]));
                    else session.sendControl(Session.msg("move","x",cursorX,"y",cursorY));
                    doubleNext=false;
                }
                touching=false;screen.getParent().requestDisallowInterceptTouchEvent(false);return true;
            case MotionEvent.ACTION_CANCEL:
                touching=false;screen.getParent().requestDisallowInterceptTouchEvent(false);return true;
            default:return touching;
        }
    }
}
