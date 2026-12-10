// Runs on the browser's audio thread, loaded from the app's own origin.
//
// DroverCapture resamples the microphone to 24 kHz mono PCM16 directly on the audio thread and transfers ready-to-send
// Int16 buffers to the page with zero copies, eliminating main-thread resampling and allocations.
//
// DroverPlayback plays 24 kHz mono audio from a continuous ring buffer on the audio thread, eliminating per-chunk
// AudioBufferSourceNode churn, chunk-boundary glitches, and jitter gaps.

const callRate = 24000;
const captureChunkSamples = 960; // 40 ms at 24 kHz

class DroverCapture extends AudioWorkletProcessor {
    constructor() {
        super();
        this.step = sampleRate / callRate;
        this.output = new Int16Array(captureChunkSamples);
        this.filled = 0;
        this.tail = new Float32Array(0);
        this.offset = 0;
    }

    pushSample(value) {
        const clamped = value < -1 ? -1 : value > 1 ? 1 : value;
        this.output[this.filled++] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
        if (this.filled === captureChunkSamples) {
            const finished = this.output;
            this.output = new Int16Array(captureChunkSamples);
            this.filled = 0;
            this.port.postMessage(finished.buffer, [finished.buffer]);
        }
    }

    process(inputs) {
        const input = inputs[0] && inputs[0][0];
        if (!input || input.length === 0) {
            return true;
        }

        if (sampleRate === callRate) {
            for (let index = 0; index < input.length; index++) {
                this.pushSample(input[index]);
            }

            return true;
        }

        if (sampleRate === callRate * 2) {
            for (let index = 0; index + 1 < input.length; index += 2) {
                this.pushSample((input[index] + input[index + 1]) * 0.5);
            }

            return true;
        }

        const tailLen = this.tail.length;
        const data = tailLen > 0 ? new Float32Array(tailLen + input.length) : input;
        if (tailLen > 0) {
            data.set(this.tail);
            data.set(input, tailLen);
        }

        const count = Math.max(0, Math.floor((data.length - this.offset) / this.step));
        for (let index = 0; index < count; index++) {
            const start = this.offset + index * this.step;
            const from = Math.floor(start);
            const to = Math.min(data.length, Math.max(from + 1, Math.ceil(start + this.step)));
            let sum = 0;
            for (let at = from; at < to; at++) {
                sum += data[at];
            }

            this.pushSample(sum / (to - from));
        }

        const used = this.offset + count * this.step;
        const whole = Math.min(data.length, Math.floor(used));
        this.tail = whole < data.length ? data.slice(whole) : new Float32Array(0);
        this.offset = used - whole;
        return true;
    }
}

class DroverPlayback extends AudioWorkletProcessor {
    constructor() {
        super();
        this.capacity = callRate * 4;
        this.ring = new Float32Array(this.capacity);
        this.readIndex = 0;
        this.writeIndex = 0;
        this.buffered = 0;
        this.playedSamples = 0;
        this.active = false;
        this.quantaSinceReport = 0;
        this.epoch = 0;
        this.port.onmessage = event => {
            const message = event.data;
            if (!message) {
                return;
            }

            if (message.type === 'push') {
                this.enqueue(new Float32Array(message.buffer));
            } else if (message.type === 'flush') {
                this.readIndex = 0;
                this.writeIndex = 0;
                this.buffered = 0;
                this.active = false;
                this.quantaSinceReport = 0;
                this.epoch = message.epoch || 0;
                this.port.postMessage({ type: 'flushed', played: this.playedSamples, epoch: this.epoch });
            }
        };
    }

    ensureCapacity(required) {
        if (required <= this.capacity) {
            return;
        }

        let nextCapacity = this.capacity;
        while (nextCapacity < required) {
            nextCapacity *= 2;
        }

        const nextRing = new Float32Array(nextCapacity);
        if (this.buffered > 0) {
            const first = Math.min(this.buffered, this.capacity - this.readIndex);
            nextRing.set(this.ring.subarray(this.readIndex, this.readIndex + first), 0);
            if (first < this.buffered) {
                nextRing.set(this.ring.subarray(0, this.buffered - first), first);
            }
        }

        this.ring = nextRing;
        this.capacity = nextCapacity;
        this.readIndex = 0;
        this.writeIndex = this.buffered;
    }

    enqueue(samples) {
        if (samples.length === 0) {
            return;
        }

        this.ensureCapacity(this.buffered + samples.length);
        const first = Math.min(samples.length, this.capacity - this.writeIndex);
        this.ring.set(samples.subarray(0, first), this.writeIndex);
        if (first < samples.length) {
            this.ring.set(samples.subarray(first), 0);
        }

        this.writeIndex = (this.writeIndex + samples.length) % this.capacity;
        this.buffered += samples.length;
        this.active = true;
    }

    process(_inputs, outputs) {
        const channel = outputs[0] && outputs[0][0];
        if (!channel) {
            return true;
        }

        if (this.buffered === 0) {
            channel.fill(0);
            return true;
        }

        const take = Math.min(channel.length, this.buffered);
        const first = Math.min(take, this.capacity - this.readIndex);
        channel.set(this.ring.subarray(this.readIndex, this.readIndex + first), 0);
        if (first < take) {
            channel.set(this.ring.subarray(0, take - first), first);
        }

        if (take < channel.length) {
            channel.fill(0, take);
        }

        this.readIndex = (this.readIndex + take) % this.capacity;
        this.buffered -= take;
        this.playedSamples += take;

        if (this.buffered === 0 && this.active) {
            this.active = false;
            this.quantaSinceReport = 0;
            this.port.postMessage({ type: 'drained', played: this.playedSamples, epoch: this.epoch });
        } else if (++this.quantaSinceReport >= 4) {
            this.quantaSinceReport = 0;
            this.port.postMessage({ type: 'progress', played: this.playedSamples, epoch: this.epoch });
        }

        return true;
    }
}

registerProcessor('drover-capture', DroverCapture);
registerProcessor('drover-playback', DroverPlayback);
