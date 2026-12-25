#!/usr/bin/env python3
"""The voice agent behind the bubble: microphone -> the dictation app -> the agent, by default those chosen in Omarchy.

Reads one JSON command per line on stdin and writes one JSON event per line on stdout.
"""
import array
import json
import math
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import wave
from collections import deque
from pathlib import Path

import agents
import safe
import speaker
import words

RATE = 16000
CHUNK = 512
HOLD_S = 0.4
SILENCE_S = 1.8
NO_SPEECH_S = 8
LONGEST_S = 300
IDLE_STOP_S = 600
RESUME_S = 12 * 3600
# How long the agent may say nothing: while it thinks, while a tool runs (a command of its own gets up to 10 minutes), after a stop.
SILENT_S = 180
SILENT_TOOL_S = 900
STOP_S = 15
SPEECH = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "omaracle"
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "omaracle/settings.json"
SESSION = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "omaracle-session.json"
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def loudness(chunk):
  samples = array.array("h", chunk)
  if not samples:
    return -90.0
  rms = math.sqrt(sum(s * s for s in samples) / len(samples))
  return 20 * math.log10(max(rms, 1) / 32768)


# Japanese has no space after a sentence.
SENTENCE = re.compile(r"[.!?:;।؟](\s|$)|[。！？]+[」』）”]*|\n")


# How files end: what is said as a word, and what is spelled.
WORDS = "bin conf desktop doc jar json log lua service tar toml yaml zip"
LETTERS = "css csv docx flac gif gz html ini jpeg jpg js kt md mkv mov mp3 mp4 odt ogg pdf png pptx py qml rs sh sql svg ts txt wav webm webp xlsx xml yml"
ENDING = "|".join(sorted((WORDS + " " + LETTERS).split(), key=len, reverse=True))
FOLDERS = re.compile(r"(?<![\w/:.~])(?:(?:~|\.{1,2})?(?:/[\w.+@-]+)+/?|(?:[\w.+@-]+/)+[\w.+@-]+\.(?:" + ENDING + r")(?![a-z0-9_]))", re.I)
FILE = re.compile(r"(?<![\w.])(\.?\w[\w.+-]*)\.(" + ENDING + r")(?![a-z0-9_])", re.I)
HIDDEN = re.compile(r"(?<![^\s(\"'“„])\.(?=[a-z])", re.I)


def base(lang):
  """The language without its region: "pt" for "pt-BR" and "pt_BR.UTF-8"."""
  return re.split(r"[-_.@]", lang)[0].lower()


def names(text, lang):
  """File names the way one says them, always the same, and of a path only its last part."""
  dot = f" {words.DOT.get(lang, 'dot')} "

  def last(match):
    path = match[0].rstrip("/.")
    return path.rsplit("/", 1)[-1] + "." * (len(match[0].rstrip("/")) - len(path))

  def file(match):
    ending = match[2] if match[2].lower() in WORDS.split() else " ".join(match[2].upper())
    return match[1].replace(".", dot) + dot + ending
  text = HIDDEN.sub(dot, FILE.sub(file, FOLDERS.sub(last, text)))
  return re.sub(r"(?<=\w)_+(?=\w)", " ", text)


def spoken(text, lang="en"):
  """What's left of a reply for the ear, as in Omalauncher's VoiceSession."""
  for pattern, instead in ((r"```.*?```", " "), (r"\[([^\]]*)\]\([^)]*\)", r"\1"), (r"https?://\S+", words.LINK.get(lang, "a link"))):
    text = re.sub(pattern, instead, text, flags=re.S)
  return " ".join(re.sub(r"[*_#`>|~]", "", names(text.replace("`", ""), lang)).split())


class Mouth:
  """Hands a reply to speaker.py sentence by sentence as it streams in."""

  def __init__(self, events, settings):
    self.events = events
    self.settings = settings
    self.process = None
    self.buffer = ""
    self.busy = False

  @staticmethod
  def installed():
    return (SPEECH / "venv/bin/python").exists() and (SPEECH / "phonon-13.3m-en/model.q8.gguf").exists()

  def feed(self, text, lang):
    self.buffer += text
    while (match := SENTENCE.search(self.buffer)) and (match.end() < len(self.buffer) or self.buffer.endswith("\n")):
      self.say(self.buffer[:match.end()], lang)
      self.buffer = self.buffer[match.end():]
    if len(self.buffer) > 2000:
      self.flush(lang)

  def flush(self, lang):
    text, self.buffer = self.buffer, ""
    self.say(text, lang)

  def start(self):
    if self.process is None and self.installed():
      self.process = subprocess.Popen(
        [str(SPEECH / "venv/bin/python"), "-B", str(Path(__file__).parent / "speaker.py"), str(SPEECH / "phonon-13.3m-en")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
      threading.Thread(target=self._read, args=(self.process,), daemon=True).start()

  def _read(self, process):
    for line in safe.lines(process.stdout, safe.TEXT):
      self.events.put(("mouth", process, json.loads(line)))
    self.events.put(("mouth", process, {"gone": True, "failed": process.wait() > 0}))

  def _send(self, message):
    try:
      self.process.stdin.write(json.dumps(message) + "\n")
      self.process.stdin.flush()
      return True
    except (OSError, ValueError):
      self.process = None
      return False

  def say(self, text, lang):
    text = spoken(text, lang)
    if not any(c.isalnum() for c in text):
      return
    for _ in range(2):
      self.start()
      if self.process is None:
        return
      if self._send({"say": text, "lang": lang, "voice": self.settings["voice"], "speed": self.settings["speed"]}):
        self.busy = True
        return

  def hush(self):
    self.buffer = ""
    self.busy = False
    if self.process:
      self._send({"stop": True})

  def close(self):
    if self.process:
      self.process.terminate()


class Ear:
  """Tells speech from the room's own noise, and when the speaker has stopped."""

  # Speech goes up and down all the time, a fan or a held chord doesn't: the least change from chunk to chunk, in dB.
  LIVELY = 1.6
  # What is this many dB quieter than the speaker is background. The speaker may get quieter too, by this many dB a second.
  BEHIND = 12
  FADE = 2
  # Soft words can look like background, so with something to hear the end takes this much longer.
  UNSURE_S = 0.7
  # A drum is over sooner than this. Much more, and someone getting quieter is cut off.
  WORD_S = 0.09

  def __init__(self):
    self.floor = None
    self.last = None
    self.moves = deque(maxlen=12)
    self.voice = -90.0
    self.run = 0.0
    self.heard = False
    self.silent = 0.0
    self.unspoken = 0.0
    self.quiet = 0.0
    self.level = 0.0

  def feed(self, db, seconds):
    if self.floor is None:
      self.floor = min(db, -45.0)
    if self.last is not None:
      self.moves.append(min(abs(db - self.last), 12))
    self.last = db
    rising = db > self.floor
    self.floor += (db - self.floor) * (0.01 if rising else 0.3)
    self.floor = max(-75.0, min(self.floor, -35.0))
    sound = db > self.floor + 10 and db > -55
    lively = len(self.moves) > 1 and sum(self.moves) / len(self.moves) >= self.LIVELY
    speech = sound and lively and db > self.voice - self.BEHIND
    self.voice -= self.FADE * seconds
    if speech:
      self.voice = db if self.voice < -80 else max(self.voice, self.voice + (db - self.voice) * 0.35)
    self.run = self.run + seconds if speech else 0.0
    if self.run >= 0.1:
      self.heard = True
    self.silent = 0.0 if sound else self.silent + seconds
    self.unspoken = 0.0 if self.run >= self.WORD_S else self.unspoken + seconds
    self.quiet = max(self.silent, self.unspoken - self.UNSURE_S)
    target = max(0.0, min(1.0, (db - self.floor - 4) / 32))
    self.level += (target - self.level) * (0.6 if target > self.level else 0.25)
    return self.level


def whisper(command, **params):
  with socket.socket(socket.AF_UNIX) as s:
    end, reply = time.monotonic() + 5, b""
    s.settimeout(5)
    s.connect(str(RUNTIME / "superwhisper/control.sock"))
    s.sendall((json.dumps({"version": 1, "command": command, **params}) + "\n").encode())
    while b"\n" not in reply:
      s.settimeout(max(0.01, end - time.monotonic()))
      chunk = s.recv(65536)
      reply += chunk
      if not chunk or len(reply) > safe.MOST:
        raise RuntimeError("superwhisper gave no answer")
  reply = json.loads(reply.partition(b"\n")[0])
  if reply.get("error"):
    raise RuntimeError(str(reply["error"]))
  return reply


def superwhisper(path, stop):
  """Superwhisper's text for a recording, without it pasting anything, and the language; "" when it heard no words."""
  done = safe.run(["superwhisper", "transcribe", str(path)], 30, stop=stop)
  try:
    job = json.loads(done.stdout)["session_id"]
  except (ValueError, KeyError, TypeError):
    raise RuntimeError((done.stderr or done.stdout).strip()[:300] or "superwhisper gave no answer")
  end, settled = time.monotonic() + 90, None
  while time.monotonic() < end:
    status = whisper("status")
    if stop.is_set():
      # Only while it is still on this recording, so that it never cancels the user's own dictation.
      if status.get("session_id") == job and status.get("phase") in ("transcribing", "processing", "warming"):
        safe.run(["superwhisper", "cancel"], 5)
      raise safe.Stopped("superwhisper was stopped")
    last = status.get("last") or {}
    if last.get("session_id") == job:
      return str(last.get("text") or "").strip(), str(last.get("language") or "")
    finished = status.get("phase") not in ("transcribing", "processing", "warming") and (status.get("session_id") or 0) >= job
    if not finished:
      settled = None
    elif settled is None:
      settled = time.monotonic()
    elif time.monotonic() - settled > 1:
      return "", ""
    time.sleep(0.03)
  raise RuntimeError("superwhisper took too long")


NO_WORDS = re.compile(r"\s*(?:[\[(][^\])]*[\])]\s*)*")


HEX_NO_SPEECH = 4


def printed(command, stop, nothing=None):
  done = safe.run(command, 120, stop=stop)
  if done.returncode and done.returncode == nothing:
    return ""
  if done.returncode:
    lines = [line for line in (done.stderr or done.stdout).splitlines() if line.strip()]
    raise RuntimeError(next((line for line in lines if line.startswith(("Error:", "hex:"))), " ".join(lines[-2:]))[:300])
  return done.stdout


def voxtype(path, stop):
  """Voxtype prints three lines about the file before the text."""
  lines = printed(["voxtype", "--quiet", "transcribe", str(path)], stop).splitlines()
  start = next((i + 1 for i, line in enumerate(lines) if line.startswith("Processing ")), 0)
  text = " ".join(" ".join(lines[start:]).split())
  return "" if NO_WORDS.fullmatch(text) else text, ""


def hex_(path, stop):
  return " ".join(printed(["hex", "transcribe", str(path)], stop, nothing=HEX_NO_SPEECH).split()), ""


DICTATION = {"superwhisper": superwhisper, "voxtype": voxtype, "hex": hex_}


# The default Phonon voice, and the names the old index could stand for.
DEFAULT_VOICE = "Harper"
OLD_INDEX = ["Zoey", "Juniper", "Everly", "Harper", "Hadley", "Delia", "Easton", "Micah", "Trevor", "Russell"]

# A voice name: letters, digits, spaces, underscores and hyphens, at most 64 of them.
VOICE_RE = re.compile(r"^[A-Za-z0-9 _-]+$")


def valid_voice(value):
  return isinstance(value, str) and 1 <= len(value) <= 64 and VOICE_RE.match(value) is not None


def valid_answer_mode(value):
  return value in ("hold", "handsfree")


def valid_auto_listen(value):
  return type(value) is bool


def valid_live_listen(value):
  return type(value) is bool


def permission_command(text):
  """allow / deny / cancel for a heard answer, as the permission flow understands them."""
  said = " ".join(re.sub(r"[^\w']+", " ", str(text).replace("’", "'")).lower().split())
  if re.fullmatch(r"(?:please |thanks |thank you )*(?:cancel|stop)(?: it| that)?", said):
    return "cancel"
  verdict = words.verdict(text, "en")
  return "allow" if verdict is True else "deny" if verdict is False else None


def assistant_question(text):
  """Whether a finished reply ends by asking the user something."""
  text = " ".join(str(text or "").strip().split())
  if not text:
    return False
  if "?" in text:
    return True
  lower = text.lower()
  return bool(re.match(r"^(?:could|can|would|will|do|does|did|should|is|are|have|has|which|what|where|when|who|why|how|may|shall)\b", lower)
              or re.search(r"\b(?:would you like|do you want|can you|should i|shall i|which .+ (?:prefer|choose|want)|let me know)\b", lower))


def speech_voices():
  """The voices installed with the speech model: {"name", "gender", "locale"} each."""
  model = SPEECH / "phonon-13.3m-en"
  directory = model / "voices"
  meta = {}
  for path in (model / "voices.json", directory / "voices.json"):
    if not path.is_file():
      continue
    try:
      data = json.loads(path.read_text())
    except (OSError, ValueError):
      continue
    if isinstance(data, list):
      for entry in data:
        if isinstance(entry, dict) and entry.get("name"):
          meta[entry["name"]] = entry
    break
  voices, names = [], set()
  if directory.is_dir():
    for path in sorted(directory.glob("*.safetensors")):
      name = path.stem
      names.add(name)
      entry = meta.get(name) or {}
      voices.append({"name": name, "gender": entry.get("gender"), "locale": entry.get("locale")})
  # The default voice is always offered.
  if DEFAULT_VOICE not in names:
    voices.append({"name": DEFAULT_VOICE, "gender": None, "locale": None})
  return voices


class Settings:
  ALLOWED = {
    "aloud": lambda v: v in ("always", "spoken"),
    "text": lambda v: v in ("always", "unspoken"),
    "voice": lambda v: valid_voice(v),
    "speed": lambda v: type(v) in (int, float) and 0.5 <= v <= 2,
    "permissions": lambda v: v in ("never", "auto", "manual"),
    "folder": lambda v: isinstance(v, str) and os.path.isabs(v),
    "muted": lambda v: type(v) is bool,
    # Empty follows Omarchy's default.
    "agent": lambda v: isinstance(v, str) and (not v or v in agents.AGENTS),
    "dictation": lambda v: isinstance(v, str) and (not v or v in DICTATION),
    # Seconds until an idle orb hides itself; 0 is never.
    "hideDelay": lambda v: type(v) is int and (v == 0 or 1 <= v <= 3600),
    "answerMode": valid_answer_mode,
    "autoListen": valid_auto_listen,
    "liveListen": valid_live_listen,
  }

  def __init__(self):
    work = Path.home() / "Work"
    self.values = {"aloud": "spoken", "text": "always", "voice": DEFAULT_VOICE, "speed": 1, "permissions": "auto", "muted": False, "agent": "", "dictation": "",
                   "hideDelay": 0, "answerMode": "hold", "autoListen": False, "liveListen": False,
                   "folder": str(work if work.is_dir() else Path.home())}
    try:
      saved = safe.read_object(CONFIG)
    except (OSError, ValueError):
      saved = {}
    for key, value in saved.items():
      if key not in self.ALLOWED:
        continue
      if key == "voice" and type(value) is int:
        # Older versions saved the voice as an index.
        self.values["voice"] = OLD_INDEX[value] if 0 <= value < len(OLD_INDEX) else DEFAULT_VOICE
        continue
      if self.ALLOWED[key](value):
        self.values[key] = value

  def __getitem__(self, key):
    return self.values[key]

  def put(self, **changes):
    if not all(key in self.ALLOWED and self.ALLOWED[key](value) for key, value in changes.items()):
      return False
    self.values.update(changes)
    # What another version saved stays, and the file may be a link into the user's dotfiles.
    try:
      path = CONFIG.resolve()
      try:
        saved = safe.read_object(path)
      except FileNotFoundError:
        saved = {}
      except ValueError:
        path.replace(path.with_name(path.name + ".broken"))
        saved = {}
      safe.write(path, json.dumps({**saved, **changes}, ensure_ascii=False, indent=2) + "\n")
    except OSError as e:
      print(f"settings: {e}", file=sys.stderr, flush=True)
    return True

  def folder(self):
    return self["folder"] if os.path.isdir(self["folder"]) else str(Path.home())


class Session:
  """The last conversation, to go on with after a break or a restart of the shell."""

  @staticmethod
  def last(folder, agent):
    try:
      saved = safe.read_object(SESSION)
      if (saved["folder"], saved["agent"]) == (folder, agent) and 0 <= time.time() - saved["used"] < RESUME_S:
        # Claude gets it as an argument, which mustn't be read as an option.
        return saved["id"] if re.match(r"[\w/]", saved["id"]) else None
    except (OSError, ValueError, KeyError, TypeError):
      pass
    return None

  @staticmethod
  def keep(agent):
    try:
      safe.write(SESSION, json.dumps({"id": agent.session, "agent": agent.name, "folder": agent.folder, "used": time.time()}))
    except OSError as e:
      print(f"session: {e}", file=sys.stderr, flush=True)

  @staticmethod
  def drop():
    SESSION.unlink(missing_ok=True)


def default(what):
  try:
    return safe.run([f"omarchy-default-{what}"], 5).stdout.strip()
  except (OSError, RuntimeError):
    return ""


def default_dictation():
  return default("dictation")


def default_agent():
  return default("agent")


def end_process(process):
  process.terminate()
  try:
    process.wait(2)
  except subprocess.TimeoutExpired:
    process.kill()
    process.wait()


def tidy():
  """Removes what a shell that ended suddenly left behind."""
  for name, seconds in (("omaracle-*.wav", 600), ("omaracle-*.md", 24 * 3600)):
    for path in RUNTIME.glob(name):
      try:
        if time.time() - path.lstat().st_mtime > seconds:
          path.unlink()
      except OSError:
        pass


class Voice:
  def __init__(self):
    self.events = queue.Queue(1000)
    self.agent = None
    self.busy = False
    self.running = 0
    self.prompted = ""
    self.asks = []
    # The question that was open when the user began to talk.
    self.about = None
    self.locked = False
    # The transcription under way: (its stop Event, its recording's path).
    self.dictating = None
    self.state = "idle"
    self.recorder = None
    # Recorders told to stop and not yet reaped: they still have the microphone.
    self.ending = set()
    self.take = 0
    self.settings = Settings()
    self.mouth = Mouth(self.events, self.settings)
    self.speechless = False
    self.told_speechless = False
    self.aloud = False
    self.lang = base(os.environ.get("LANG") or "en")
    # The language the bubble asks in, and the only one a yes counts in.
    self.asks_in = "en"
    self.dictation = ""
    self.held = False
    self.modifier = False
    self.pressed = 0.0
    self.used = self.heard = time.monotonic()
    self.told_silent = False
    self.stopping = None
    # Auto-listen and live microphone: a window in which the microphone is open
    # and what is heard next is (also) an answer. window_token cancels timers.
    self.answer_window = False
    self.answer_tries = 0
    self.live_listening = False
    self.window_token = 0
    self.last_reply = ""
    self.cache_agent = None
    self.cache_dictation = None
    self.superwhisper_source = None

  def emit(self, event, **fields):
    print(json.dumps({"event": event, **fields}, ensure_ascii=False), flush=True)

  def settle(self):
    self.become("asking" if self.asks else "working" if self.busy else "idle")
    # Live microphone: whenever things go quiet with the orb open, listen again.
    if self.live_listening and self.state == "idle" and not self.asks and not self.locked \
        and not self.settings["muted"] and self.settings["liveListen"]:
      self.schedule_listen(0.25, "live")

  def schedule_listen(self, delay, kind, retries=60):
    """Opens the microphone after a delay, unless cancelled, locked, muted,
    already listening, or the voice is still speaking (it would hear itself)."""
    self.window_token += 1
    token = self.window_token

    def fire(left):
      if token != self.window_token or self.locked or self.settings["muted"]:
        return
      if self.state in ("listening", "transcribing"):
        return
      if kind == "answer" and not self.answer_window:
        return
      if kind == "live" and (not self.live_listening or self.asks):
        return
      if self.mouth.busy:
        if left > 0:
          threading.Timer(0.4, fire, args=(left - 1,)).start()
        elif kind == "answer":
          self.answer_window = False
        return
      dictation = self.settings["dictation"] or self.cache_dictation or default_dictation()
      if dictation not in DICTATION or not shutil.which(dictation):
        if kind == "answer":
          self.answer_window = False
        return
      self.listen()

    threading.Timer(delay, fire, args=(retries,)).start()

  def open_answer_window(self, for_ask):
    if self.locked or self.settings["muted"] or self.state in ("listening", "transcribing"):
      return
    if for_ask:
      if self.settings["answerMode"] != "handsfree" or not self.asks:
        return
    elif not self.settings["autoListen"] or self.asks:
      return
    self.answer_window = True
    self.schedule_listen(0.35, "answer")

  def open_answer_window_for_reply(self, text):
    if self.asks or self.locked or self.settings["muted"] or not self.settings["autoListen"]:
      return
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", " ".join(str(text or "").split()).strip()) if s]
    if sentences and assistant_question(sentences[-1]):
      self.answer_window = True
      self.schedule_listen(0.35, "answer")

  def set_live_listening(self, enabled):
    self.live_listening = bool(enabled) and self.settings["liveListen"] and not self.locked and not self.settings["muted"]
    if not self.live_listening:
      self.window_token += 1
      if self.state == "listening" and not self.answer_window:
        self.drop_recording()
        self.settle()
      return
    self.settle()

  def stop_windows(self):
    """Lock, mute, end: no answer window or live listening survives."""
    self.answer_window = False
    self.answer_tries = 0
    self.live_listening = False
    self.window_token += 1

  def become(self, state):
    if state != self.state:
      self.state = state
      self.emit("state", state=state)

  def run(self):
    try:
      self._run()
    finally:
      self.drop_recording()
      self.drop_transcription()
      for recorder in list(self.ending):
        end_process(recorder)
      self.mouth.close()
      if self.agent:
        self.agent.finish()

  def _run(self):
    self.tell_settings()
    threading.Thread(target=self._commands, daemon=True).start()
    while True:
      self.watch()
      try:
        kind, *rest = self.events.get(timeout=5 if self.busy else 30)
      except queue.Empty:
        if self.agent and not self.busy and self.state == "idle" and time.monotonic() - self.used > IDLE_STOP_S and not self.unfinished():
          self.forget(idle=True)
        continue
      self.used = time.monotonic()
      if kind == "quit":
        break
      getattr(self, "on_" + kind)(*rest)

  def unfinished(self):
    """Whether something that the agent started in the background still runs."""
    return bool(self.agent and (self.running or self.agent.left_running()))

  def watch(self):
    """Says so when the agent has gone quiet, and ends it only when it ignores a stop too."""
    if not self.busy or not self.agent or self.asks:
      return
    now = time.monotonic()
    if self.stopping is not None and now - self.stopping > STOP_S:
      self.leave()
      self.emit("error", what="stuck", detail="")
      if self.state not in ("listening", "transcribing"):
        self.settle()
    elif not self.told_silent and now - self.heard > (SILENT_TOOL_S if self.agent.tools else SILENT_S):
      self.told_silent = True
      self.emit("error", what="silent", detail="")

  def stirred(self):
    self.heard, self.told_silent = time.monotonic(), False

  def tell_settings(self):
    if self.cache_agent is None:
      self.cache_agent = default_agent()
    if self.cache_dictation is None:
      self.cache_dictation = default_dictation()
    defaults = {"agent": self.cache_agent, "dictation": self.cache_dictation}
    installed = {"agent": [name for name in agents.AGENTS if not agents.trouble(name)], "dictation": [name for name in DICTATION if shutil.which(name)]}
    name = self.settings["agent"] or defaults["agent"]
    self.emit("settings", using=name, defaults=defaults, choices=installed, asks=not name or name in agents.ASKS, acts=name in agents.ACTS, installed=self.mouth.installed() and not self.speechless, speechless=self.speechless, voices=speech_voices(), **self.settings.values)

  def speaks(self):
    return self.mouth.installed() and not self.speechless and not self.locked and not self.settings["muted"] and (self.aloud or self.settings["aloud"] == "always")

  def aloud_in(self, command, key):
    """Omaracle's own text and its language, or the English one where the voice doesn't speak the language."""
    lang = base(str(command.get("lang") or self.lang))
    if lang in speaker.SPOKEN:
      return str(command.get(key) or ""), lang
    return str(command.get("english") or ""), "en"

  def say(self, text, lang):
    self.mouth.say(text, lang)
    if self.mouth.busy:
      self.emit("speaking")

  def change(self, key, value, sample, lang):
    if key == "agent":
      self.cache_agent = None
    elif key == "dictation":
      self.cache_dictation = None
    if key == "aloud":
      done = self.settings.put(muted=True) if value == "never" else self.settings.put(aloud=value, muted=False)
    else:
      done = self.settings.put(**{key: value})
    self.tell_settings()
    if not done:
      return
    if self.settings["muted"] and key == "aloud":
      self.hush()
    elif key == "permissions" and self.agent:
      # Questions already open still need an answer of their own.
      self.agent.permit(value)
    elif key == "liveListen":
      self.set_live_listening(value is True)
    elif key in ("voice", "speed") and sample and self.state not in ("listening", "transcribing"):
      self.hush()
      self.say(sample, lang)

  def hush(self):
    was = self.mouth.busy
    self.mouth.hush()
    if was:
      self.emit("quiet")

  def on_mouth(self, process, event):
    if event.get("failed") and not self.speechless:
      self.speechless = True
      self.tell_settings()
    if process is not self.mouth.process:
      return
    if event.get("word") and self.mouth.busy:
      self.emit("word")
    elif event.get("quiet") or event.get("gone"):
      if event.get("gone"):
        self.mouth.process = None
      if self.mouth.busy:
        self.mouth.busy = False
        self.emit("quiet")

  def _commands(self):
    for line in safe.lines(sys.stdin, 4 * safe.TEXT):
      try:
        command = json.loads(line)
      except ValueError:
        continue
      if isinstance(command, dict):
        self.events.put(("command", command))
    self.events.put(("quit",))

  def on_command(self, command):
    do = command.get("do")
    if do == "press":
      self.held, self.pressed, self.modifier = True, time.monotonic(), command.get("modifier") is True
      if self.state == "listening":
        self.finish()
      elif self.state != "transcribing":
        self.listen()
    elif do == "release":
      long = self.held and time.monotonic() - self.pressed >= HOLD_S
      self.held = False
      if long and self.state == "listening":
        self.finish()
      elif self.modifier and self.state == "listening":
        if self.asks:
          self.finish()
        else:
          self.drop_recording()
          self.settle()
    elif do == "finish" and self.state == "listening":
      self.finish()
    elif do == "cancel":
      self.answer_window = False
      self.answer_tries = 0
      if self.state == "listening":
        self.drop_recording()
        self.settle()
      elif self.state == "transcribing":
        self.drop_transcription()
        self.settle()
      elif self.mouth.busy and not self.busy:
        self.hush()
      elif self.busy:
        self.interrupt()
    elif do == "end":
      self.stop_windows()
      self.drop_recording()
      self.drop_transcription()
      if self.busy:
        self.interrupt()
      if self.unfinished():
        self.leave()
      self.hush()
      self.settle()
    elif do == "live":
      self.set_live_listening(command.get("enabled") is True)
    elif do == "lock":
      self.locked = command.get("locked") is True
      if self.locked:
        self.stop_windows()
        self.drop_recording()
        self.drop_transcription()
        self.hush()
        self.settle()
    elif do == "language":
      self.asks_in = str(command.get("lang") or "en")
    elif do == "hush":
      self.hush()
    elif do == "mute":
      self.settings.put(muted=not self.settings["muted"])
      if self.settings["muted"]:
        self.stop_windows()
        self.drop_recording()
        self.hush()
        self.settle()
      elif self.settings["liveListen"]:
        self.set_live_listening(True)
      self.tell_settings()
    elif do == "settings":
      if self.speechless:
        # It may have been installed again since. If not, it fails at once.
        self.speechless = False
        self.mouth.start()
      self.tell_settings()
    elif do == "set" and command.get("key") == "permissions" and command.get("value") == "never" and (self.locked or command.get("confirmed") is not True):
      # To let every agent do everything, now and later, takes the settings' own confirmation.
      self.tell_settings()
    elif do == "set":
      self.change(str(command.get("key")), command.get("value"), *self.aloud_in(command, "sample"))
    elif do == "speak":
      if self.speaks() and self.asks:
        self.mouth.flush(self.lang)
        self.say(*self.aloud_in(command, "text"))
    elif do == "say" and str(command.get("text") or "").strip():
      # Text from another program never answers a question: only the buttons or the user's voice do.
      if self.locked or self.asks:
        self.emit("error", what="locked" if self.locked else "typed", detail="")
        self.settle()
        return
      self.aloud = command.get("aloud") is True
      self.said(str(command["text"]).strip()[:safe.TEXT], None)
    elif do == "answer" and not self.locked:
      self.answer(str(command.get("id")), command.get("allow") is True)
    elif do == "new":
      self.drop_recording()
      self.drop_transcription()
      self.forget()
      self.settle()

  def leave(self):
    """Ends the agent and what it runs, but not the conversation."""
    if self.agent:
      self.agent.stop()
    self.agent, self.busy, self.running, self.asks, self.stopping = None, False, 0, [], None
    self.answer_window = False
    self.answer_tries = 0

  def forget(self, idle=False):
    self.leave()
    if not idle:
      Session.drop()
    self.hush()
    self.emit("forgotten", idle=idle)

  # ---- listening

  def listen(self):
    if self.locked:
      return
    self.drop_transcription()
    self.about = self.asks[0] if self.asks else None
    self.hush()
    self.dictation = self.settings["dictation"] or default_dictation()
    if self.dictation not in DICTATION or not shutil.which(self.dictation):
      what = "nodictation" if not self.dictation else "missing" if self.dictation in DICTATION else "otherdictation"
      self.emit("error", what=what, detail=self.dictation)
      self.settle()
      return
    self.speechless = False
    if not self.settings["muted"]:
      self.mouth.start()
    command = ["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16", "--raw"]
    if self.dictation == "superwhisper":
      device = self.superwhisper_source
      if not device:
        try:
          found = whisper("audio_get").get("effectiveDevice")
          if found:
            self.superwhisper_source = str(found)
            device = self.superwhisper_source
        except (OSError, ValueError, RuntimeError):
          pass
      if device:
        command += ["--target", str(device)]
    device = os.environ.get("OMARACLE_SOURCE")
    if device:
      command[command.index("--target") + 1 if "--target" in command else len(command):] = \
        [device] if "--target" in command else ["--target", device]
    try:
      self.recorder = subprocess.Popen(command + ["-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError as e:
      self.emit("error", what="microphone", detail=str(e))
      return
    threading.Thread(target=self._record, args=(self.recorder, self.take), daemon=True).start()
    self.become("listening")

  def _record(self, recorder, take):
    ear, sound, started = Ear(), bytearray(), time.monotonic()
    # The first moment is the microphone settling, and whatever the voice
    # itself is still saying then must not be heard as the user.
    guard_until = started + 0.3
    # A read can wait for the microphone, so the limit is kept by the clock as well.
    deadline = threading.Timer(LONGEST_S, end_process, (recorder,))
    deadline.daemon = True
    deadline.start()
    while True:
      chunk = recorder.stdout.read(CHUNK * 2)
      if len(chunk) < CHUNK * 2:
        break
      if not self.mouth.busy and time.monotonic() >= guard_until:
        sound += chunk
      level = ear.feed(loudness(chunk), CHUNK / RATE)
      self.events.put(("level", take, level))
      seconds = len(sound) / 2 / RATE
      if not self.held and (ear.heard and ear.quiet >= SILENCE_S or not ear.heard and seconds >= NO_SPEECH_S) \
          or time.monotonic() - started >= LONGEST_S:
        recorder.terminate()
        break
    deadline.cancel()
    end_process(recorder)
    if not sound and time.monotonic() - started < 2:
      self.events.put(("recorded", take, None, False))
    else:
      self.events.put(("recorded", take, bytes(sound), ear.heard))

  def on_level(self, take, level):
    if take == self.take and self.state == "listening":
      self.emit("level", level=round(level, 3))

  def end_recorder(self, recorder):
    """Ends it in the background, killed if SIGTERM doesn't do it within 2 s, and keeps it until it is reaped."""
    self.ending.add(recorder)
    def end():
      try:
        end_process(recorder)
      finally:
        self.ending.discard(recorder)
    threading.Thread(target=end, daemon=True).start()

  def finish(self):
    if self.recorder:
      self.end_recorder(self.recorder)

  def drop_recording(self):
    if self.recorder:
      self.take += 1
      self.end_recorder(self.recorder)
      self.recorder = None

  def drop_transcription(self):
    """Whatever the dictation app was told, its result is thrown away; it is stopped, and the recording deleted, at once."""
    self.take += 1
    if self.dictating:
      stop, path = self.dictating
      stop.set()
      Path(path).unlink(missing_ok=True)
      self.dictating = None

  def on_recorded(self, take, sound, heard):
    if take != self.take:
      return
    self.recorder = None
    if sound is None:
      self.answer_window = False
      self.emit("error", what="microphone", detail="")
      self.settle()
    elif not heard:
      # Silence in an answer window ends the window; it does not reopen itself.
      self.answer_window = False
      self.answer_tries = 0
      self.emit("unheard")
      self.settle()
    else:
      path = None
      try:
        handle, path = tempfile.mkstemp(prefix="omaracle-", suffix=".wav", dir=RUNTIME)
        with os.fdopen(handle, "wb") as file, wave.open(file, "wb") as out:
          out.setnchannels(1)
          out.setsampwidth(2)
          out.setframerate(RATE)
          out.writeframes(sound)
      except (OSError, wave.Error) as e:
        if path:
          Path(path).unlink(missing_ok=True)
        self.emit("error", what="dictation", detail=str(e))
        self.settle()
        return
      self.dictating = (threading.Event(), path)
      self.become("transcribing")
      threading.Thread(target=self._transcribe, args=(take, *self.dictating, DICTATION[self.dictation]), daemon=True).start()

  def _transcribe(self, take, stop, path, transcribe):
    try:
      self.events.put(("transcribed", take, *transcribe(path, stop), None))
    except Exception as e:
      self.events.put(("transcribed", take, "", "", str(e)))
    finally:
      Path(path).unlink(missing_ok=True)

  def on_transcribed(self, take, text, lang, error):
    if take != self.take:
      return
    self.dictating = None
    if error:
      self.answer_window = False
      self.emit("error", what="dictation", detail=error)
      self.settle()
    elif not text:
      self.answer_window = False
      self.answer_tries = 0
      self.emit("unheard")
      self.settle()
    else:
      was_window = self.answer_window
      self.answer_window = False
      if was_window and self.asks and self.about == self.asks[0]:
        if permission_command(text) == "cancel":
          self.answer_tries = 0
          self.interrupt()
          return
        if words.verdict(text, self.asks_in) is None and words.unclear(text):
          if self.answer_tries < 1:
            self.answer_tries += 1
            self.emit("unheard")
            self.answer_window = True
            self.schedule_listen(0.3, "answer")
          else:
            self.answer_tries = 0
            self.emit("error", what="unclear", detail="")
            self.settle()
          return
        self.answer_tries = 0
      self.aloud, self.lang = True, base(lang) or self.lang
      self.said(text[:safe.TEXT], self.about)

  # ---- the agent

  def said(self, text, about):
    """What the user said; about is the question that was open when they began to talk, the only one it can answer."""
    answer = words.verdict(text, self.asks_in)
    unclear = answer is None and words.unclear(text)
    asked = self.asks and about == self.asks[0]
    if self.asks and not asked and (answer or unclear):
      # The question came after they began to talk, so this is no yes to it.
      self.emit("error", what="late", detail="")
      self.settle()
      return
    if asked and unclear:
      self.emit("error", what="unclear", detail="")
      self.settle()
      return
    if asked:
      ask = self.asks[0]
      if answer is not None:
        self.answer(ask, answer)
      else:
        self.emit("you", text=text)
        self.answer(ask, False, text)
      return
    if self.busy and answer is False:
      self.interrupt()
      self.settle()
      return
    self.emit("you", text=text)
    if not self.agent or not self.busy:
      name, folder = self.settings["agent"] or default_agent(), self.settings.folder()
      trouble = agents.trouble(name) if name else "noagent"
      if self.agent and (trouble or (self.agent.name, self.agent.folder, self.agent.permissions) != (name, folder, self.settings["permissions"])):
        self.leave()
      if trouble:
        self.hand_over(name, text, trouble)
        return
    self.prompted = text
    self.last_reply = ""
    if self.agent or self.start(name, folder, Session.last(folder, name)):
      self.busy = True
      self.stirred()
      self.agent.prompt(text)
    self.settle()

  def start(self, name, folder, resume=None):
    try:
      self.agent = agents.start(name, self.events, self.settings["permissions"], folder, resume)
    except OSError as e:
      self.emit("error", what="agent", detail=str(e))
      return False
    if not self.agent:
      self.hand_over(name, self.prompted, "nomodel")
    return bool(self.agent)

  def hand_over(self, name, text, trouble):
    """To a terminal, where `omarchy agent` can install or start what's missing, but asks for no permission."""
    if trouble == "noagent" or self.settings["permissions"] == "manual":
      self.emit("error", what=trouble, detail=name)
    else:
      if self.aloud:
        text += "\n\n(I said this aloud, so words may have been misheard.)"
      # Arguments can be read by every user of the computer, so the words go into a file.
      tidy()
      try:
        handle, path = tempfile.mkstemp(prefix="omaracle-", suffix=".md", dir=RUNTIME)
        with open(handle, "w") as file:
          file.write(text + "\n")
        command = ["omarchy-agent", "--agent", name, "--prompt"] if self.settings["agent"] else ["omarchy-agent-prompt"]
        subprocess.Popen([*command, f"Read {path}: it holds what I just said to you. Do or answer that."],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                         cwd=self.settings.folder())
        self.emit("terminal", agent=name)
      except OSError as e:
        self.emit("error", what="agent", detail=str(e))
    self.settle()

  def interrupt(self):
    self.hush()
    for ask in list(self.asks):
      self.answer(ask, False)
    if self.agent:
      if self.busy and self.stopping is None:
        self.stopping = time.monotonic()
      self.agent.interrupt()

  def answer(self, ask, allow, instead=None):
    if ask not in self.asks:
      return
    self.asks.remove(ask)
    self.stirred()
    self.agent.answer(ask, allow, instead)
    self.emit("unask", id=ask)
    self.settle()

  def on_agent(self, agent, event):
    if agent is not self.agent:
      return
    self.stirred()
    try:
      read = agent.read(event)
    except (AttributeError, KeyError, TypeError, ValueError) as e:
      # A message in a shape that isn't known. What it asked for stays undone.
      print(f"{agent.name}: {type(e).__name__}", file=sys.stderr, flush=True)
      return
    for out in read:
      if out["event"] == "lost":
        self.leave()
        Session.drop()
        if self.start(agent.name, agent.folder):
          self.busy = True
          self.agent.prompt(self.prompted)
        self.settle()
        return
      if out["event"] == "failed":
        self.leave()
        self.emit("error", what="agent", detail=out["error"][:400])
        self.settle()
        return
      if out["event"] == "tasks":
        self.running = out["running"]
        continue
      if out["event"] == "turn":
        # Also one that Claude starts by itself, when something in the background is done.
        self.busy = True
        self.last_reply = ""
        if agent.session:
          Session.keep(agent)
        continue
      if out["event"] == "ask":
        self.asks.append(out["id"])
        self.answer_tries = 0
        self.open_answer_window(True)
      elif out["event"] == "unask" and out["id"] in self.asks:
        self.asks.remove(out["id"])
      elif out["event"] == "done":
        self.busy = False
        self.asks = []
        self.stopping = None
        if agent.session:
          Session.keep(agent)
        reply, self.last_reply = self.last_reply, ""
        if not self.asks:
          self.open_answer_window_for_reply(reply)
      if self.speaks() and self.state not in ("listening", "transcribing"):
        if out["event"] == "text":
          self.mouth.feed(out["text"], self.lang)
        elif out["event"] in ("paragraph", "step", "done"):
          self.mouth.flush(self.lang)
        if self.mouth.busy:
          self.emit("speaking")
      if out["event"] == "text":
        self.last_reply = (self.last_reply + str(out.get("text") or ""))[-safe.TEXT:]
        out["aloud"] = self.speaks()
      event = out.pop("event")
      self.emit(event, **out)
      if event == "done" and self.speechless and not self.told_speechless:
        self.told_speechless = True
        self.emit("error", what="speech", detail="")
    if self.state not in ("listening", "transcribing"):
      self.settle()

  def on_gone(self, agent, _):
    if agent is not self.agent:
      return
    detail = " ".join(agent.errors)[-400:]
    was_busy = self.busy
    self.agent, self.busy, self.running, self.asks, self.stopping = None, False, 0, [], None
    if was_busy:
      self.emit("error", what="agent", detail=detail)
    if self.state not in ("listening", "transcribing"):
      self.settle()


if __name__ == "__main__":
  signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
  missing = [p for p in ("pw-record",) if not shutil.which(p)]
  tidy()
  voice = Voice()
  for program in missing:
    voice.emit("error", what="missing", detail=program)
  voice.run()
