/* Sounds made in the browser: a metronome whose pitch tells the instrument, and a small drum kit. */
const sound = {
  // The kick is the ordinary click; each other voice sits a little higher.
  clicks: { kick: 800, snare: 1100, tom: 1400, cymbal: 2000 },
  context: null,

  /** Browsers only allow sound after a tap, so call this from one. */
  wake() {
    // Without this, an iPhone in silent mode would mute the clicks but not the song.
    if (navigator.audioSession) navigator.audioSession.type = "playback";
    this.context ||= new AudioContext();
    this.context.resume();
  },

  /** A gain that fades to silence, already connected. */
  fade(level, when, length) {
    const out = this.context.createGain();
    out.gain.setValueAtTime(level, when);
    out.gain.exponentialRampToValueAtTime(0.001, when + length);
    out.connect(this.context.destination);
    return out;
  },

  tone(out, when, length, from, to = from) {
    const wave = this.context.createOscillator();
    wave.frequency.setValueAtTime(from, when);
    if (to !== from) wave.frequency.exponentialRampToValueAtTime(to, when + 0.12);
    wave.connect(out);
    wave.start(when);
    wave.stop(when + length);
  },

  click(voice, when) {
    const length = 0.06;
    this.tone(this.fade(voice === "cymbal" ? 0.18 : 0.5, when, length), when, length, this.clicks[voice]);
  },

  drum(voice, when) {
    if (voice === "kick" || voice === "tom") {
      const [from, to] = voice === "kick" ? [150, 45] : [220, 110];
      this.tone(this.fade(0.8, when, 0.28), when, 0.28, from, to);
      return;
    }
    const ctx = this.context;
    if (!this.noise) {
      this.noise = ctx.createBuffer(1, ctx.sampleRate / 4, ctx.sampleRate);
      const data = this.noise.getChannelData(0);
      for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
    }
    const [level, length, pitch] = voice === "snare" ? [0.4, 0.17, 1400] : [0.16, 0.06, 7500];
    const hiss = ctx.createBufferSource();
    const filter = ctx.createBiquadFilter();
    hiss.buffer = this.noise;
    filter.type = "highpass";
    filter.frequency.value = pitch;
    hiss.connect(filter).connect(this.fade(level, when, length));
    hiss.start(when);
    hiss.stop(when + length);
  },
};
