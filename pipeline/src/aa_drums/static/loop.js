/* A measure that loops with sound: the figure on the first page and the practice exercises.
   Works on the elements whose ids start with `prefix`. */
const ICONS = {
  play: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M7 4v16l13-8z"/></svg>',
  pause: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg>',
};

class Loop {
  constructor(prefix) {
    this.part = (name) => document.getElementById(prefix + name);
    this.dial = new Dial(this.part("Dial"));
    this.voice = "click"; // or "drum"
    this.playing = false;
    this.part("Play").addEventListener("click", () => (this.playing ? this.stop() : this.start()));
    this.part("Tempo").addEventListener("input", (e) => this.setTempo(Number(e.target.value)));
    this.part("Sound").addEventListener("click", (e) => {
      const { voice } = e.target.dataset;
      if (!voice) return;
      this.voice = voice;
      for (const button of this.part("Sound").children) button.setAttribute("aria-pressed", button === e.target);
    });
    document.addEventListener("visibilitychange", () => { if (document.hidden) this.stop(); });
    this.showButton();
  }

  get bpm() {
    return Number(this.part("Tempo").value);
  }

  /** `bar` is {meter, slots, voices, groups?}. */
  setBar(bar) {
    this.bar = { ...bar, voices: structuredClone(bar.voices) };
    this.setTempo(this.bpm);
    this.restart();
    this.refresh();
  }

  refresh() {
    this.dial.draw({ ...this.bar, beats: beatTurns(this.bar.meter, this.bar.groups || undefined) });
    listVoices(this.part("Voices"), this.bar.slots, this.bar.voices);
  }

  restart() {
    if (sound.context) this.began = sound.context.currentTime + 0.08;
    this.next = 0;
  }

  setTempo(bpm) {
    const before = this.seconds;
    const [count, unit] = this.bar.meter.split("/").map(Number);
    this.seconds = ((count * 4) / unit) * (60 / bpm);
    this.part("Tempo").value = bpm;
    this.part("Bpm").textContent = `${bpm} BPM`;
    if (!this.playing) return;
    const now = sound.context.currentTime; // keep the hand where it is
    this.began = now - ((now - this.began) * this.seconds) / before;
  }

  /** Queue the strokes of the next tenth of a second, then draw. */
  tick() {
    if (!this.playing) return;
    const now = sound.context.currentTime;
    const step = this.seconds / this.bar.slots;
    while (this.began + this.next * step < now + 0.1) {
      const slot = this.next % this.bar.slots;
      const when = Math.max(now, this.began + this.next * step);
      for (const [voice, slots] of Object.entries(this.bar.voices)) if (slots.includes(slot)) sound[this.voice](voice, when);
      this.next++;
    }
    this.dial.move((Math.max(0, now - this.began) / this.seconds) % 1, this.seconds);
    requestAnimationFrame(() => this.tick());
  }

  start() {
    sound.wake();
    this.playing = true;
    setTimeout(() => { this.part("Status").hidden = !this.playing || sound.context.state === "running"; }, 800);
    this.restart();
    this.showButton();
    this.tick();
  }

  stop() {
    if (!this.playing) return;
    this.playing = false;
    sound.sleep();
    this.part("Status").hidden = true;
    this.dial.rest();
    this.showButton();
  }

  showButton() {
    this.part("Play").innerHTML = this.playing ? ICONS.pause : ICONS.play;
    this.part("Play").setAttribute("aria-label", this.playing ? "Parar a figura" : "Tocar a figura");
  }
}
