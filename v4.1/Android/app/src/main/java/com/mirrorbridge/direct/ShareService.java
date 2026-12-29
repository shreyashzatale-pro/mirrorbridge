package com.mirrorbridge.direct;

import android.app.*;
import android.content.*;
import android.graphics.*;
import android.hardware.display.*;
import android.media.*;
import android.media.projection.*;
import android.os.*;
import android.util.DisplayMetrics;
import android.view.WindowManager;
import java.io.ByteArrayOutputStream;

public final class ShareService extends Service {
    static volatile ShareService active;
    private volatile boolean sharing,control;
    private MediaProjection projection;
    private VirtualDisplay display;
    private ImageReader reader;
    private HandlerThread worker;
    private long last,lastSent;
    private byte[] lastFrame;
    private int originalWidth,originalHeight;
    private int frameInterval=125,jpegQuality=58;
    static boolean canControl(Context c){
        ShareService s=active;
        return s!=null&&s.sharing&&s.control&&Session.get(c).connected&&!c.getSystemService(KeyguardManager.class).isKeyguardLocked();
    }
    @Override public IBinder onBind(Intent i){return null;}
    @Override public int onStartCommand(Intent i,int flags,int startId){
        if(i==null||"STOP".equals(i.getAction())){stopSelf();return START_NOT_STICKY;}
        if(sharing)return START_NOT_STICKY;
        try{
            if(!Session.get(this).connected){stopSelf();return START_NOT_STICKY;}
            NotificationManager nm=getSystemService(NotificationManager.class);
            nm.createNotificationChannel(new NotificationChannel("share","Active screen sharing",NotificationManager.IMPORTANCE_LOW));
            PendingIntent stop=PendingIntent.getService(this,1,new Intent(this,ShareService.class).setAction("STOP"),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
            Notification notice=new Notification.Builder(this,"share").setSmallIcon(android.R.drawable.ic_menu_view)
                .setContentTitle("MirrorBridge is sharing your screen").setContentText("Tap Stop to end remote access").setOngoing(true)
                .addAction(android.R.drawable.ic_menu_close_clear_cancel,"Stop",stop).build();
            startForeground(1,notice);
            Intent result=i.getParcelableExtra("result");
            if(result==null){stopSelf();return START_NOT_STICKY;}
            projection=getSystemService(MediaProjectionManager.class).getMediaProjection(Activity.RESULT_OK,result);
            if(projection==null){stopSelf();return START_NOT_STICKY;}
            projection.registerCallback(new MediaProjection.Callback(){@Override public void onStop(){stopSelf();}},new Handler(Looper.getMainLooper()));
            DisplayMetrics m=new DisplayMetrics();getSystemService(WindowManager.class).getDefaultDisplay().getRealMetrics(m);
            originalWidth=m.widthPixels;originalHeight=m.heightPixels;
            int profile=Math.max(0,Math.min(2,i.getIntExtra("profile",1)));
            int[] edges={640,1000,1450},intervals={250,125,83},qualities={40,58,75};
            frameInterval=intervals[profile];jpegQuality=qualities[profile];
            double scale=Math.min(1.0,(double)edges[profile]/Math.max(originalWidth,originalHeight));
            int w=Math.max(1,(int)(originalWidth*scale)),h=Math.max(1,(int)(originalHeight*scale));
            worker=new HandlerThread("MirrorBridge capture");worker.start();
            reader=ImageReader.newInstance(w,h,PixelFormat.RGBA_8888,2);
            sharing=true;control=i.getBooleanExtra("control",false)&&BridgeAccess.active!=null;active=this;
            display=projection.createVirtualDisplay("MirrorBridge",w,h,m.densityDpi,DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,reader.getSurface(),null,null);
            Session.get(this).share(true,control);
            reader.setOnImageAvailableListener(r->capture(r,w,h),new Handler(worker.getLooper()));
        }catch(Exception e){Session session=Session.get(this);session.status="Phone capture could not start: "+e.getClass().getSimpleName();session.notifyUI();stopSelf();}
        return START_NOT_STICKY;
    }
    private void capture(ImageReader r,int w,int h){
        try(Image im=r.acquireLatestImage()){
            if(im==null||!sharing||!Session.get(this).connected)return;
            if(getSystemService(KeyguardManager.class).isKeyguardLocked()){stopSelf();return;}
            // Disconnect sharing on rotation instead of allowing mismatched remote touch coordinates.
            DisplayMetrics m=new DisplayMetrics();getSystemService(WindowManager.class).getDefaultDisplay().getRealMetrics(m);
            if(m.widthPixels!=originalWidth||m.heightPixels!=originalHeight){stopSelf();return;}
            long now=SystemClock.elapsedRealtime();if(now-last<frameInterval)return;last=now;
            Image.Plane plane=im.getPlanes()[0];int padded=plane.getRowStride()/plane.getPixelStride();
            Bitmap bmp=Bitmap.createBitmap(padded,h,Bitmap.Config.ARGB_8888);
            bmp.copyPixelsFromBuffer(plane.getBuffer());
            Bitmap crop=Bitmap.createBitmap(bmp,0,0,w,h);
            ByteArrayOutputStream bytes=new ByteArrayOutputStream();crop.compress(Bitmap.CompressFormat.JPEG,jpegQuality,bytes);
            byte[] data=bytes.toByteArray();
            if(data.length>=Session.MAX){bytes.reset();crop.compress(Bitmap.CompressFormat.JPEG,45,bytes);data=bytes.toByteArray();}
            if(sharing&&data.length<Session.MAX&&(now-lastSent>2000||!java.util.Arrays.equals(lastFrame,data))){lastFrame=data;lastSent=now;Session.get(this).sendFrame(data);}
            if(crop!=bmp)crop.recycle();bmp.recycle();
        }catch(Exception ignored){}
    }
    @Override public void onDestroy(){
        sharing=false;control=false;if(active==this)active=null;Session.get(this).share(false,false);
        if(display!=null)display.release();if(reader!=null)reader.close();
        if(projection!=null)projection.stop();if(worker!=null)worker.quitSafely();
        stopForeground(STOP_FOREGROUND_REMOVE);super.onDestroy();
    }
}
