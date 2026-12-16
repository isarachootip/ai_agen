"""Vanilla JS Web Audio full-duplex live voice call module injected into embed.js."""

WIDGET_LIVE_VOICE_JS = """
  function initLiveVoice(hdr,box,CFG,vid,onAfterCall){
    if(!CFG.realtimeVoice||!window.WebSocket||!navigator.mediaDevices)return;
    var callBtn=document.createElement("button");callBtn.textContent="📞 โทรสด";
    callBtn.style.cssText="background:rgba(255,255,255,.2);border:1px solid rgba(255,255,255,.5);"
      +"color:#fff;border-radius:999px;padding:4px 10px;font-size:12px;cursor:pointer;";
    hdr.insertBefore(callBtn,hdr.lastChild);
    var ov=document.createElement("div");
    ov.style.cssText="display:none;flex-direction:column;gap:8px;padding:12px;background:#0f172a;"
      +"color:#f8fafc;border-bottom:1px solid #334155;font-size:12px;";
    var st=document.createElement("div");st.style.fontWeight="600";ov.appendChild(st);
    var cap=document.createElement("div");
    cap.style.cssText="min-height:36px;max-height:72px;overflow-y:auto;color:#cbd5e1;";
    ov.appendChild(cap);
    var row=document.createElement("div");row.style.cssText="display:flex;gap:8px;";
    var mut=document.createElement("button");mut.textContent="ปิดไมค์";
    mut.style.cssText="flex:1;padding:6px;border-radius:8px;border:1px solid #475569;"
      +"background:#1e293b;color:#fff;cursor:pointer;";
    var end=document.createElement("button");end.textContent="วางสาย";
    end.style.cssText="flex:1;padding:6px;border-radius:8px;border:none;background:#dc2626;"
      +"color:#fff;cursor:pointer;";
    row.appendChild(mut);row.appendChild(end);ov.appendChild(row);
    box.insertBefore(ov,box.children[1]);
    var ws=null,ac=null,micStream=null,proc=null,muted=false,nextT=0,playing=[];
    function toB64(bytes){
      var bin="";for(var i=0;i<bytes.length;i++)bin+=String.fromCharCode(bytes[i]);
      return btoa(bin);
    }
    function fromB64(b64){
      var bin=atob(b64),out=new Uint8Array(bin.length);
      for(var i=0;i<bin.length;i++)out[i]=bin.charCodeAt(i);
      return out;
    }
    function downsample16k(f32,inRate){
      var ratio=inRate/16000,len=Math.max(1,Math.round(f32.length/ratio)),pcm=new Int16Array(len);
      for(var i=0;i<len;i++){
        var s=Math.max(-1,Math.min(1,f32[Math.min(f32.length-1,Math.round(i*ratio))]));
        pcm[i]=s<0?s*32768:s*32767;
      }
      return new Uint8Array(pcm.buffer);
    }
    function stopPlayback(){
      playing.forEach(function(s){try{s.stop();}catch(e){}});playing=[];
      if(ac)nextT=ac.currentTime;
    }
    function playPcm24k(b64,rate){
      if(!ac)return;
      var u8=fromB64(b64),i16=new Int16Array(u8.buffer),f32=new Float32Array(i16.length);
      for(var i=0;i<i16.length;i++)f32[i]=i16[i]/32768;
      var buf=ac.createBuffer(1,f32.length,rate||24000);buf.getChannelData(0).set(f32);
      var src=ac.createBufferSource();src.buffer=buf;src.connect(ac.destination);
      var startAt=Math.max(ac.currentTime+0.02,nextT);src.start(startAt);
      nextT=startAt+buf.duration;playing.push(src);
    }
    function hangup(){
      stopPlayback();
      if(proc){try{proc.disconnect();}catch(e){}proc=null;}
      if(micStream){micStream.getTracks().forEach(function(t){t.stop();});micStream=null;}
      if(ac){try{ac.close();}catch(e){}ac=null;}
      if(ws){try{ws.close();}catch(e){}ws=null;}
      ov.style.display="none";callBtn.disabled=false;muted=false;mut.textContent="ปิดไมค์";
      if(onAfterCall)onAfterCall();
    }
    mut.onclick=function(){muted=!muted;mut.textContent=muted?"เปิดไมค์":"ปิดไมค์";};
    end.onclick=hangup;
    callBtn.onclick=function(){
      if(ws)return;
      callBtn.disabled=true;ov.style.display="flex";st.textContent="กำลังเชื่อมต่อสายเสียง...";
      cap.textContent="";
      var wsBase=CFG.apiBase.replace(/^http/,"ws");
      var url=wsBase+"/widget/"+CFG.channelId+"/live?visitor_id="+encodeURIComponent(vid);
      ws=new WebSocket(url);
      ws.onmessage=function(ev){
        var m=JSON.parse(ev.data);
        if(m.type==="session_ready"){st.textContent="กำลังฟัง — พูดคุยกับ "+CFG.shopName;}
        else if(m.type==="audio"){playPcm24k(m.data,m.sample_rate);}
        else if(m.type==="interrupted"){stopPlayback();}
        else if(m.type==="tool_status"){
          st.textContent=m.status==="searching"?"กำลังค้นข้อมูลร้าน...":"กำลังตอบกลับ...";
        }else if(m.type==="transcript"&&m.text){
          cap.textContent=(m.role==="customer"?"คุณ: ":"AI: ")+m.text;
        }else if(m.type==="handoff"){
          st.textContent="กำลังส่งต่อแอดมิน...";cap.textContent=m.message||"";
        }else if(m.type==="error"){st.textContent=m.message||"เชื่อมต่อขัดข้อง";}
      };
      ws.onclose=hangup;ws.onerror=hangup;
      ws.onopen=function(){
        navigator.mediaDevices.getUserMedia({audio:true}).then(function(stream){
          micStream=stream;
          var AC=window.AudioContext||window.webkitAudioContext;ac=new AC();nextT=ac.currentTime;
          var src=ac.createMediaStreamSource(stream);
          proc=ac.createScriptProcessor(4096,1,1);
          proc.onaudioprocess=function(e){
            if(muted||!ws||ws.readyState!==1)return;
            var pcm=downsample16k(e.inputBuffer.getChannelData(0),ac.sampleRate);
            ws.send(JSON.stringify({type:"audio",data:toB64(pcm)}));
          };
          src.connect(proc);proc.connect(ac.destination);
        }).catch(function(){st.textContent="ไม่สามารถเข้าถึงไมโครโฟนได้";});
      };
    };
  }
"""
