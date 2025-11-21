// AudioWorkletProcessor for real-time audio processing
class AudioProcessor extends AudioWorkletProcessor {
  process(inputs, outputs, parameters) {
    const input = inputs[0];
    
    if (input.length > 0) {
      const audioData = input[0]; // Float32Array
      
      // Float32Array를 Int16Array로 변환 (VITO API 요구사항)
      const int16Data = new Int16Array(audioData.length);
      for (let i = 0; i < audioData.length; i++) {
        const s = Math.max(-1, Math.min(1, audioData[i]));
        int16Data[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
      }
      
      // 메인 스레드로 오디오 데이터 전송
      this.port.postMessage(int16Data.buffer, [int16Data.buffer]);
    }
    
    return true; // Keep processor alive
  }
}

registerProcessor('audio-processor', AudioProcessor);
