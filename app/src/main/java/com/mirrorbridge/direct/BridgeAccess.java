package com.mirrorbridge.direct;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.graphics.Path;
import android.os.Bundle;
import android.util.DisplayMetrics;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import org.json.JSONObject;

public final class BridgeAccess extends AccessibilityService {
    static volatile BridgeAccess active;
    @Override protected void onServiceConnected(){active=this;}
    @Override public void onAccessibilityEvent(AccessibilityEvent e){}
    @Override public void onInterrupt(){}
    @Override public void onDestroy(){if(active==this)active=null;super.onDestroy();}
    static void dispatch(JSONObject j){
        BridgeAccess service=active;
        if(service!=null)Session.MAIN.post(()->{if(active==service&&ShareService.canControl(service))service.control(j);});
    }
    private double coord(JSONObject j,String k){
        double d=j.optDouble(k,Double.NaN);if(!Double.isFinite(d)||d<0||d>1)throw new IllegalArgumentException();return d;
    }
    private void control(JSONObject j){
        try{
            String t=j.optString("type");
            if(t.equals("tap")||t.equals("long")||t.equals("swipe")){
                DisplayMetrics m=new DisplayMetrics();getSystemService(WindowManager.class).getDefaultDisplay().getRealMetrics(m);
                Path p=new Path();p.moveTo((float)(coord(j,"x")*(m.widthPixels-1)),(float)(coord(j,"y")*(m.heightPixels-1)));
                if(t.equals("swipe"))p.lineTo((float)(coord(j,"toX")*(m.widthPixels-1)),(float)(coord(j,"toY")*(m.heightPixels-1)));
                dispatchGesture(new GestureDescription.Builder().addStroke(new GestureDescription.StrokeDescription(p,0,t.equals("tap")?50:t.equals("long")?650:220)).build(),null,null);
            }else if(t.equals("key")){
                String k=j.optString("key");
                if(k.equals("back"))performGlobalAction(GLOBAL_ACTION_BACK);
                else if(k.equals("home"))performGlobalAction(GLOBAL_ACTION_HOME);
                else if(k.equals("recents"))performGlobalAction(GLOBAL_ACTION_RECENTS);
            }else if(t.equals("text")){
                String text=j.optString("text");if(text.isEmpty()||text.length()>240)return;
                AccessibilityNodeInfo focus=findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
                if(focus==null)return;
                try{if(focus.isEditable()&&!focus.isPassword()){
                    Bundle b=new Bundle();b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,text);
                    focus.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT,b);
                }}finally{focus.recycle();}
            }
        }catch(Exception ignored){}
    }
}
