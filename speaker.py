"""Reads text aloud with Phonon (ptts), in a process of its own so the model's memory goes when it exits.

Reads {"say": text, "lang": code, "voice": name, "speed": 1.0} or {"stop": true} per line; writes {"word": true} as it speaks and {"quiet": true}
once everything is read.
"""
import array
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

IDLE_S = 300
FIRST, FIRST_MIN, MOST = 80, 20, 200
ENDS, PAUSES = ".!?…。！？", ",;:–—，；：、"
# The languages the settings and questions come in; Phonon itself speaks English only.
LANGUAGES = set("en ko ja ar bg cs da de el es et fi fr hi hr hu id it lt lv nl pl pt ro ru sk sl sv tr uk vi".split())
SPOKEN = {"en"}
QUIET = 0.01


def wordy(text):
  return any(c.isalnum() for c in text)


def parts(text, first):
  """Pieces short enough to be ready soon; the very first may end at a comma."""
  out, rest = [], text.strip()
  if first and len(rest) > FIRST:
    cut = next((i for i in range(FIRST_MIN, min(len(rest) - 1, MOST)) if rest[i] in PAUSES and rest[i + 1].isspace()), None)
    if cut:
      out.append(rest[:cut + 1])
      rest = rest[cut + 1:].strip()
  while len(rest) > MOST:
    cut = max((i for i in range(MOST) if rest[i] in PAUSES + ENDS), default=-1) + 1
    if cut <= MOST // 2:
      cut = rest.rfind(" ", 0, MOST)
    if cut < MOST // 2:
      cut = MOST
    out.append(rest[:cut].strip())
    rest = rest[cut:].strip()
  return [p for p in out + [rest] if wordy(p)]


def delta(speed):
  """duration_delta for this speed: 1/speed - 1, between -0.5 and 1."""
  return max(-0.5, min(1.0, 1.0 / speed - 1.0))


# The same, under the name the model calls the condition.
duration_delta = delta


class Speaker:
  def __init__(self, model):
    self.model = Path(model)
    self.tts = None
    # Sound is large and made faster than it plays.
    self.texts, self.pieces = queue.Queue(), queue.Queue(4)
    self.generation = 0
    self.player = None
    self.lock = threading.Lock()
    self.left = 0

  def load(self):
    import ptts
    ptts.set_num_threads(4)
    self.tts = ptts.TTS(str(self.model), lang="en", quant="q8")

  def make(self, text, lang, voice, speed):
    if not speed > 0:
      speed = 1.0
    # The speed chooses the duration of the speech, as a condition on the model.
    self.tts.set_conditions({"duration_delta": delta(speed)})
    try:
      stream = self.tts.stream(text, voice=voice)
    except LookupError:
      if voice is None:
        raise
      # An unknown voice falls back to the default voice.
      stream = self.tts.stream(text, voice=None)
    samples = array.array("f")
    for chunk in stream:
      samples.extend(float(x) for x in chunk)
    return samples, self.tts.sample_rate

  def emit(self, **event):
    print(json.dumps(event), flush=True)

  def say(self, text, lang, voice, speed):
    with self.lock:
      new = parts(text, self.left == 0)
      self.left += len(new)
      for part in new:
        self.texts.put((part, lang, voice, speed, self.generation))
      if self.left == 0:
        self.emit(quiet=True)

  def stop(self):
    with self.lock:
      self.generation += 1
      self.left = 0
      if self.player:
        self.player.kill()

  def finish(self, generation):
    with self.lock:
      if generation != self.generation:
        return
      if self.left > 1:
        self.left -= 1
        return
      player, self.player = self.player, None
    if player:
      player.stdin.close()
      player.wait()
    with self.lock:
      if generation == self.generation and self.left == 1:
        # The last piece is played, so all is read: the quiet ends the speech.
        self.emit(quiet=True)
        self.left = 0

  def generate(self):
    self.load()
    while True:
      *text, generation = self.texts.get()
      if generation == self.generation:
        samples, rate = self.make(*text)
        self.pieces.put((samples, rate, generation))

  def start(self, rate):
    command = ["pw-cat", "--playback", "--raw", "--rate", str(rate), "--channels", "1", "--format", "f32"]
    sink = os.environ.get("OMARACLE_SINK")
    if sink:
      command += ["--target", sink]
    return subprocess.Popen(command + ["-"], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)

  def play(self):
    while True:
      samples, rate, generation = self.pieces.get()
      try:
        with self.lock:
          if generation != self.generation:
            continue
          fresh = not self.player or self.player.poll() is not None
          if fresh:
            self.player = self.start(rate)
          player = self.player
        if fresh:
          player.stdin.write(bytes(4 * (rate * 300 // 1000)))
        for at in range(0, len(samples), rate // 4):
          if generation != self.generation:
            break
          player.stdin.write(samples[at:at + rate // 4].tobytes())
          player.stdin.flush()
          self.emit(word=True)
      except OSError:
        pass
      finally:
        self.finish(generation)

  def run(self):
    lines = queue.Queue()

    def read():
      for line in sys.stdin:
        lines.put(line)
      lines.put(None)

    def guard(work):
      try:
        work()
      except Exception as e:
        print(f"speaker: {e!r}", file=sys.stderr, flush=True)
        os._exit(1)
    for work in (read, self.generate, self.play):
      threading.Thread(target=guard, args=(work,), daemon=True).start()
    eof = False
    while True:
      try:
        line = lines.get(timeout=IDLE_S if not eof else 1)
      except queue.Empty:
        if self.left == 0:
          break
        continue
      if line is None:
        eof = True
        continue
      command = json.loads(line)
      if command.get("stop"):
        self.stop()
      elif command.get("say"):
        voice = command.get("voice")
        if not isinstance(voice, str) or not voice:
          voice = None
        speed = command.get("speed")
        try:
          speed = float(speed or 1)
        except (TypeError, ValueError):
          speed = 1.0
        if not speed > 0:
          speed = 1.0
        self.say(str(command["say"]), str(command.get("lang") or "en"), voice, speed)
    self.stop()


if __name__ == "__main__":
  Speaker(sys.argv[1]).run()
