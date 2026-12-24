/* PCM only, no local recording. Rates are independent of the host sound card. */
class CallAudio extends AudioWorkletProcessor {
  constructor() {
    super();this.tx=new Int16Array(640);this.txAt=0;this.weight=0;this.sum=0;
    this.rx=new Float32Array(8192);this.read=0;this.write=0;this.count=0;
    this.phase=0;this.warm=false;this.active=false;this.muted=false;this.frames=0;this.peak=0;
    this.port.onmessage=({data})=>{
      if(data.type==='active'){this.active=data.value;this.txAt=0;this.weight=0;this.sum=0;}
      if(data.type==='mute')this.muted=data.value;
      if(data.type==='pcm'){
        const bytes=new DataView(data.buffer),n=bytes.byteLength/2;
        if(n>4096)return;
        if(this.count+n>3840){this.read=this.write;this.count=0;this.phase=0;this.warm=false;}
        for(let i=0;i<n;i++){this.rx[this.write]=bytes.getInt16(i*2,true)/32768;this.write=(this.write+1)%8192;this.count++;}
      }
    };
  }
  process(inputs,outputs) {
    const input=inputs[0]?.[0],output=outputs[0][0];
    if(input&&this.active){
      const ratio=sampleRate/32000;
      for(let i=0;i<input.length;i++){
        const value=this.muted?0:input[i];this.peak=Math.max(this.peak,Math.abs(value));
        let left=1;
        while(left>1e-9){const used=Math.min(left,ratio-this.weight);this.sum+=value*used;this.weight+=used;left-=used;
          if(this.weight>=ratio-1e-9){this.tx[this.txAt++]=Math.max(-32768,Math.min(32767,Math.round(this.sum/ratio*32767)));this.weight=0;this.sum=0;
            if(this.txAt===640){const buffer=this.tx.buffer;this.port.postMessage({type:'pcm',buffer},[buffer]);this.tx=new Int16Array(640);this.txAt=0;}}
        }
      }
    }
    if(!this.warm&&this.count>=960)this.warm=true;
    for(let i=0;i<output.length;i++){
      if(this.warm&&this.count>1){const a=this.rx[this.read],b=this.rx[(this.read+1)%8192];output[i]=a+(b-a)*this.phase;
        this.phase+=16000/sampleRate;while(this.phase>=1&&this.count){this.read=(this.read+1)%8192;this.count--;this.phase--;}
      }else{output[i]=0;this.warm=false;this.phase=0;}
    }
    this.frames+=output.length;
    if(this.frames>=sampleRate/5){this.port.postMessage({type:'level',value:this.peak});this.frames=0;this.peak=0;}
    return true;
  }
}
registerProcessor('39wrt-call-audio',CallAudio);
