import json
import math
import os
import queue
import re
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent.parent))
import agents
import safe
import shortcuts
import speaker
import voice
import words


def agent():
  it = agents.Claude.__new__(agents.Claude)
  it.asked, it.tools, it.sent, it.resume, it.session = {}, set(), [], None, None
  it.name, it.folder, it.permissions = "claude", "/work", "auto"
  it._send = it.sent.append
  return it


class Verdict(unittest.TestCase):
  def test_yes_no_and_neither(self):
    for said in ("Yes.", "Yeah, go ahead", "Okay!", "Yes please.", "okay thanks", "please do"):
      self.assertIs(words.verdict(said, "en"), True, said)
    for said in ("No.", "stop", "never mind", "No, thank you.", "Don’t do it!", "please stop", "no no no"):
      self.assertIs(words.verdict(said, "en"), False, said)
    for said in ("No, put it in Downloads", "yesterday's notes", "jagged", "open the browser", ""):
      self.assertIsNone(words.verdict(said, "en"), said)
      self.assertFalse(words.unclear(said), said)

  def test_a_yes_with_anything_else_is_none(self):
    for said, lang in (("Okay, cancel.", "en"), ("ok wait", "en"), ("ok no", "en"), ("Yes, but not the second file.", "en"), ("do it later", "en"),
                       ("sure but use the trash instead", "en"), ("yes what does it delete", "en"), ("ja aber nicht alle", "de"),
                       ("Oui, mais pas le deuxième", "fr"), ("Tak, ale nie wszystkie", "pl"), ("はい、でも二つ目は残して", "ja"),
                       ("हाँ लेकिन दूसरी नहीं", "hi"), ("Да, но не всё", "ru"), ("네 근데 하나만", "ko")):
      self.assertIsNone(words.verdict(said, lang), said)

  def test_every_language_can_say_yes_and_no(self):
    for said, lang in (("Ja, danke.", "de"), ("Oui, merci.", "fr"), ("¡Sí!", "es-MX"), ("Tak, proszę.", "pl"), ("Да, пожалуйста.", "ru"), ("ΝΑΙ.", "el"),
                       ("Evet, tamam.", "tr"), ("نعم، شكرًا.", "ar"), ("हाँ।", "hi"), ("जी हाँ", "hi"), ("はい、お願いします。", "ja"), ("はいお願いします", "ja"),
                       ("네, 해주세요.", "ko"), (unicodedata.normalize("NFD", "Được rồi."), "vi"), ("Ja tak", "da"), ("Ja tack", "sv")):
      self.assertIs(words.verdict(said, lang), True, said)
    for said in ("Nein.", "hör auf", "Non merci.", "Nej tak.", "İptal!", "HAYIR", "Нет.", "Όχι!", "لا، شكرًا", "नहीं।", "जी नहीं, धन्यवाद", "いいえ、結構です。",
                 "아니요.", "Không, cảm ơn."):
      for lang in words.ANSWERS:
        self.assertIs(words.verdict(said, lang), False, (said, lang))

  def test_a_yes_counts_only_in_the_language_of_the_question(self):
    # Danish thanks is Polish for yes.
    self.assertIs(words.verdict("Tak.", "pl"), True)
    for said, lang in (("Tak.", "da"), ("tak tak", "da"), ("Tak.", "en"), ("Ja.", "en"), ("Ya.", "es"), ("Yes.", "da"), ("Да.", "en"), ("Tak.", "zh-CN")):
      self.assertIsNone(words.verdict(said, lang), (said, lang))
      self.assertTrue(words.unclear(said), said)

  def test_thanks_and_politeness_are_never_a_yes(self):
    for said in (words.POLITE + "|" + words.UNCLEAR).split("|"):
      self.assertTrue(words.unclear(said), said)
      for lang in words.ANSWERS:
        if (said, lang) != ("tak", "pl"):
          self.assertIsNot(words.verdict(said, lang), True, (said, lang))

  def test_no_word_is_both_yes_and_no(self):
    for lang, (yes, no) in words.ANSWERS.items():
      for word in yes.split("|"):
        self.assertIs(words.verdict(word, lang), True, (lang, word))
      for word in no.split("|"):
        self.assertIs(words.verdict(word, lang), False, (lang, word))

  def test_a_word_over_and_over_is_decided_at_once(self):
    began = time.monotonic()
    for word in ("yes", "please do", "tak", "जी हाँ", "thank you", "stop"):
      self.assertIsNone(words.verdict(f"{word} " * 2000 + "x", "en"), word)
    self.assertLess(time.monotonic() - began, 10)


class Translations(unittest.TestCase):
  def test_catalogs_are_complete_and_their_words_are_understood(self):
    folder = Path(__file__).parent.parent / "i18n"
    english = json.loads((folder / "en.json").read_text())
    catalogs = {path.stem: json.loads(path.read_text()) for path in folder.glob("*.json")}
    # All of Omarchy's; Brazil has its own beside Portugal's, and Mexico's is "es".
    unspoken = set("bn ca fa fil ga he is ms no si sr sw ta th ur uz zh-CN zh-TW".split())
    self.assertEqual(set(catalogs), speaker.LANGUAGES | {"pt-BR"} | unspoken)
    for lang, texts in catalogs.items():
      self.assertEqual(list(texts), list(english), lang)
      for key, text in texts.items():
        self.assertTrue(text.strip(), (lang, key))
        self.assertEqual(text.count("%1"), english[key].count("%1"), (lang, key))
      self.assertIn(texts["permissions.auto"], texts["error.cantask"], lang)
      if lang in unspoken:
        # The question is read aloud in English and answered in it.
        for key in ("phase.asking", "error.late", "error.unclear"):
          for answer in ("yes", "no"):
            self.assertRegex(texts[key], rf"(?<![A-Za-z]){answer}(?![A-Za-z])", (lang, key))
        self.assertIn("stop", texts["error.silent"], lang)
        self.assertIs(words.verdict("Yes.", lang), True, lang)
        self.assertIs(words.verdict("No.", lang), False, lang)
        continue
      self.assertIn(texts["stop"], texts["error.silent"], lang)
      self.assertIs(words.verdict(texts["allow"], lang), True, lang)
      # What the bubble asks for is what counts.
      self.assertIn(words.ANSWERS[lang.split("-")[0]][0].split("|")[0], texts["phase.asking"], lang)
      for key in ("deny", "stop", "cancel"):
        self.assertIs(words.verdict(texts[key], lang), False, (lang, key))
    for lang in speaker.LANGUAGES - {"en"}:
      for table in (words.ANSWERS, words.DOT, words.LINK):
        self.assertIn(lang, table)


class Ears(unittest.TestCase):
  def feed(self, ear, db, seconds, swing=0):
    for i in range(int(seconds / 0.032)):
      ear.feed(db + swing * math.sin(i), 0.032)

  def test_room_noise_is_not_speech(self):
    ear = voice.Ear()
    self.feed(ear, -50, 5)
    self.assertFalse(ear.heard)

  def test_speech_then_silence(self):
    ear = voice.Ear()
    self.feed(ear, -60, 0.5)
    self.feed(ear, -25, 1, 5)
    self.assertTrue(ear.heard)
    self.assertLess(ear.quiet, 0.1)
    self.assertGreater(ear.level, 0.5)
    self.feed(ear, -60, voice.SILENCE_S + 0.1)
    self.assertGreaterEqual(ear.quiet, voice.SILENCE_S)

  def test_speaking_at_once(self):
    ear = voice.Ear()
    self.feed(ear, -22, 0.5, 5)
    self.assertTrue(ear.heard)

  def test_a_fan_starting_is_not_speech(self):
    ear = voice.Ear()
    self.feed(ear, -65, 0.5)
    for i in range(100):
      ear.feed(-65 + i * 0.3, 0.032)
    self.feed(ear, -35, 3, 0.3)
    self.assertFalse(ear.heard)

  def test_a_drum_does_not_keep_it_listening(self):
    ear = voice.Ear()
    self.feed(ear, -20, 1, 5)
    for _ in range(6):
      self.feed(ear, -22, 0.07, 5)
      self.feed(ear, -45, 0.45, 4)
    self.assertGreaterEqual(ear.quiet, voice.SILENCE_S)

  def test_the_end_is_noticed_over_music(self):
    ear = voice.Ear()
    self.feed(ear, -42, 0.5, 4)
    self.feed(ear, -20, 1, 5)
    self.feed(ear, -42, voice.SILENCE_S + ear.UNSURE_S + 0.1, 4)
    self.assertTrue(ear.heard)
    self.assertGreaterEqual(ear.quiet, voice.SILENCE_S)

  def test_loudness(self):
    tone = voice.array.array("h", [int(16384 * math.sin(i / 5)) for i in range(512)])
    self.assertAlmostEqual(voice.loudness(tone.tobytes()), -9, delta=0.5)


class ClaudeEvents(unittest.TestCase):
  def test_text_only_from_the_main_agent(self):
    delta = {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hi"}}}
    self.assertEqual(agent().read(delta), [{"event": "text", "text": "hi"}])
    self.assertEqual(agent().read({**delta, "parent_tool_use_id": "t"}), [])

  def test_ask_then_yes_returns_the_input(self):
    it, tool = agent(), {"command": "rm x", "description": "Remove x"}
    ask = it.read({"type": "control_request", "request_id": "r", "request": {"subtype": "can_use_tool", "tool_name": "Bash", "input": tool}})
    self.assertEqual(ask, [{"event": "ask", "id": "r", "verb": "run", "what": "Remove x", "detail": "rm x"}])
    it.answer("r", True)
    self.assertEqual(it.sent[-1]["response"]["response"], {"behavior": "allow", "updatedInput": tool})
    it.answer("r", True)
    self.assertEqual(len(it.sent), 1)

  def test_refusal_carries_what_was_said(self):
    it = agent()
    it.asked["r"] = {}
    it.answer("r", False, "use trash instead")
    self.assertIn("use trash instead", it.sent[-1]["response"]["response"]["message"])

  def test_failed_result(self):
    self.assertEqual(agent().read({"type": "result", "is_error": True, "result": "no login"}), [{"event": "done", "error": "no login"}])


def link(kind, **more):
  """An agent without its process."""
  it, sent = None, []
  with mock.patch.object(agents.subprocess, "Popen"), mock.patch.object(agents.threading, "Thread"), \
       mock.patch.object(kind, "_send", lambda self, message: sent.append(message)):
    it = kind(more.pop("name", "x"), None, more.pop("permissions", "auto"), "/work", more.pop("resume", None), **more)
  it._send, it.sent_, it._programs = sent.append, sent, lambda: set()
  return it


class AcpEvents(unittest.TestCase):
  def ready(self, *prompts, **more):
    it = link(agents.Acp, serve=["x"], **more)
    for text in prompts:
      it.prompt(text)
    it.read({"id": 1, "result": {"agentCapabilities": {"loadSession": True}}})
    self.began = it.read({"id": 2, "result": {"sessionId": "s"}})
    return it

  def update(self, it, **update):
    return it.read({"method": "session/update", "params": {"update": update}})

  def test_requests_wait_for_the_agent_and_for_each_other(self):
    it = self.ready("one", "two")
    self.assertEqual(self.began, [{"event": "turn"}])
    asked = [m for m in it.sent_ if m["method"] == "session/prompt"]
    self.assertEqual(len(asked), 1)
    self.assertTrue(asked[0]["params"]["prompt"][0]["text"].endswith("\n\none"))
    self.assertEqual(it.read({"id": 3, "result": {"stopReason": "end_turn"}}), [{"event": "done", "error": ""}, {"event": "turn"}])
    self.assertEqual(it.sent_[-1]["params"]["prompt"][0]["text"], "two")

  def test_stopped_before_it_is_ready(self):
    it = link(agents.Acp, serve=["x"])
    it.prompt("one")
    it.interrupt()
    it.read({"id": 1, "result": {}})
    self.assertEqual(it.read({"id": 2, "result": {"sessionId": "s"}}), [{"event": "done", "error": ""}])

  def ask(self, it, *kinds):
    self.update(it, sessionUpdate="tool_call", toolCallId="t", title="sh", kind="execute", rawInput={"command": "rm x", "description": "Remove x"})
    return it.read({"id": 0, "method": "session/request_permission", "params": {"toolCall": {"toolCallId": "t", "rawInput": {}},
                    "options": [{"optionId": kind + "!", "kind": kind} for kind in kinds]}})

  def test_a_question_shows_what_an_earlier_message_said(self):
    it = self.ready("one")
    self.assertEqual(self.ask(it, "allow_always", "allow_once"), [{"event": "ask", "id": "p0", "verb": "run", "what": "Remove x", "detail": "rm x"}])
    it.answer("p0", True)
    self.assertEqual(it.sent_[-1]["result"], {"outcome": {"outcome": "selected", "optionId": "allow_once!"}})

  def test_a_no_without_such_an_option_is_still_no(self):
    it = self.ready("one")
    self.ask(it, "allow_once")
    it.answer("p0", False, "use the trash")
    self.assertEqual(it.sent_[-1]["result"], {"outcome": {"outcome": "cancelled"}})
    it.read({"id": 3, "result": {"stopReason": "cancelled"}})
    self.assertIn("use the trash", it.sent_[-1]["params"]["prompt"][0]["text"])

  def test_a_yes_is_never_for_always(self):
    it = self.ready("one")
    self.ask(it, "allow_always")
    it.answer("p0", True)
    self.assertEqual(it.sent_[-1]["result"], {"outcome": {"outcome": "cancelled"}})

  def test_what_is_too_long_to_show_is_refused(self):
    it = self.ready("one")
    out = it.read({"id": 0, "method": "session/request_permission", "params": {"options": [{"optionId": "n", "kind": "reject_once"}],
                   "toolCall": {"toolCallId": "t", "kind": "execute", "rawInput": {"command": "x" * (safe.TEXT + 1)}}}})
    self.assertEqual(out, [])
    self.assertEqual(it.sent_[-1]["result"], {"outcome": {"outcome": "selected", "optionId": "n"}})

  def test_the_old_conversation_is_not_read_again_and_can_be_gone(self):
    it = link(agents.Acp, serve=["x"], resume="old")
    it.prompt("one")
    it.read({"id": 1, "result": {"agentCapabilities": {"loadSession": True}}})
    self.assertEqual(it.sent_[-1]["method"], "session/load")
    self.assertEqual(self.update(it, sessionUpdate="agent_message_chunk", content={"type": "text", "text": "old"}), [])
    self.assertEqual(it.read({"id": 2, "error": {"code": 1, "message": "gone"}}), [{"event": "lost"}])

  def test_no_login_says_why(self):
    it = link(agents.Acp, serve=["x"])
    it.read({"id": 1, "result": {}})
    self.assertEqual(it.read({"id": 2, "error": {"code": -32000, "message": "Authentication required"}}), [{"event": "failed", "error": "Authentication required"}])

  def test_only_finished_background_work_begins_a_turn(self):
    it = self.ready("one")
    it.read({"id": 3, "result": {"stopReason": "end_turn"}})
    late = dict(sessionUpdate="agent_message_chunk", content={"type": "text", "text": "Hi."})
    self.assertEqual(self.update(it, **late), [])
    def tasks(status):
      return it.read({"method": "_x.ai/session_notification", "params": {"update": {"sessionUpdate": "background_tasks", "tasks": [{"status": status}]}}})
    self.assertEqual(tasks("running"), [{"event": "tasks", "running": 1}])
    self.assertEqual(it.left_running(), 1)
    self.assertEqual(tasks("completed"), [{"event": "tasks", "running": 0}])
    self.assertEqual([e["event"] for e in self.update(it, **late)], ["turn", "paragraph", "text"])
    it.prompt("two")
    self.assertEqual(it.waiting, ["two"])
    self.assertEqual([e["event"] for e in it.read({"method": "_x.ai/session_notification", "params": {"update": {"sessionUpdate": "turn_completed"}}})], ["done", "turn"])

  def test_steps(self):
    for call, step in (({"kind": "read", "title": "Read `/a/b.txt`", "locations": [{"path": "/a/b.txt"}]}, ("read", "b.txt")),
                       ({"kind": "delete", "rawInput": {"path": "/a/b"}}, ("delete", "b")),
                       ({"kind": "edit", "content": [{"type": "diff", "path": "/a/c"}]}, ("edit", "c")),
                       ({"kind": "execute", "title": "$ ls"}, ("run", "ls")),
                       ({"kind": "fetch", "rawInput": {"url": "https://a.b/c"}}, ("read", "a.b")),
                       ({"title": "todo"}, ("tool", "todo")), ({}, ("tool", "a tool"))):
      self.assertEqual(agents.acp_step(call), step)

  def test_opencode_asks_only_when_told_to(self):
    config = {mode: json.loads(link(agents.Acp, serve=["x"], config="C").environment(mode)["C"]) for mode in ("auto", "manual")}
    self.assertNotIn("permission", config["auto"])
    self.assertEqual(next(iter(config["manual"]["permission"].items())), ("*", "ask"))

  def test_grok_asks_by_a_hook_when_told_to(self):
    # Its rules, and Claude's bypassPermissions, allow everything whatever the mode is. A hook's ask goes before them.
    manual, auto = agents.grok("manual"), agents.grok("auto")
    self.assertNotIn("--plugin-dir", auto)
    folder = Path(manual[manual.index("--plugin-dir") + 1])
    hook = json.loads((folder / "hooks/hooks.json").read_text())["hooks"]["PreToolUse"][0]
    self.assertTrue(hook["hooks"][0]["failClosed"])
    self.assertIn('"ask"', hook["hooks"][0]["command"])
    self.assertEqual(json.loads((folder / "plugin.json").read_text())["name"], "omaracle")
    reads = re.compile(hook["matcher"])
    self.assertEqual([t for t in ("write", "edit", "run_terminal_command", "delete", "read_file", "grep") if reads.search(t)],
                     ["write", "edit", "run_terminal_command", "delete"])


class CodexEvents(unittest.TestCase):
  def ready(self, **more):
    it = link(agents.Codex, **more)
    it.prompt("one")
    it.read({"id": 1, "result": {}})
    it.read({"id": 2, "result": {"thread": {"id": "t"}}})
    return it

  def test_who_is_asked(self):
    for mode, policy, reviewer in (("auto", "on-request", "auto_review"), ("manual", "untrusted", "user")):
      params = next(m["params"] for m in self.ready(permissions=mode).sent_ if m["method"] == "thread/start")
      self.assertEqual((params["approvalPolicy"], params["approvalsReviewer"], params["sandbox"]), (policy, reviewer, "workspace-write"))

  def test_a_stop_before_the_turn_has_a_name(self):
    it = self.ready()
    it.interrupt()
    self.assertNotEqual(it.sent_[-1]["method"], "turn/interrupt")
    it.read({"id": 3, "result": {"turn": {"id": "u"}}})
    self.assertEqual(it.sent_[-1]["params"], {"threadId": "t", "turnId": "u"})

  def test_a_deletion_is_called_one(self):
    it = self.ready()
    it.read({"method": "item/started", "params": {"item": {"id": "i", "type": "fileChange", "changes": [{"path": "/a/b.txt", "kind": {"type": "delete"}}]}}})
    ask = it.read({"method": "item/fileChange/requestApproval", "id": 7, "params": {"itemId": "i"}})
    self.assertEqual((ask[0]["verb"], ask[0]["what"]), ("delete", "b.txt"))
    it.answer(ask[0]["id"], False)
    self.assertEqual(it.sent_[-1], {"id": 7, "result": {"decision": "decline"}})

  def test_a_question_shows_every_file(self):
    it = self.ready()
    it.read({"method": "item/started", "params": {"item": {"id": "i", "type": "fileChange", "changes": [
      {"path": "/a/b", "kind": {"type": "update"}}, {"path": "/a/c", "kind": {"type": "delete"}}]}}})
    ask, = it.read({"method": "item/fileChange/requestApproval", "id": 7, "params": {"itemId": "i"}})
    self.assertEqual((ask["what"], ask["detail"]), ("b +1", "edit /a/b\ndelete /a/c"))

  def test_the_shell_around_a_command_is_left_out(self):
    self.assertEqual(agents.Codex.unwrap("/bin/bash -lc 'ls -la'"), "ls -la")
    self.assertEqual(agents.Codex.unwrap("ls 'a b'"), "ls 'a b'")


class PiEvents(unittest.TestCase):
  def test_nothing_is_done_when_it_cannot_ask(self):
    for loaded, event in ((False, "failed"), (True, "turn")):
      it = link(agents.Pi, permissions="manual")
      it.prompt("one")
      if loaded:
        it.read({"type": "extension_ui_request", "id": "a", "method": "setStatus", "statusKey": "omaracle"})
      out = it.read({"type": "response", "id": "v1", "success": True, "data": {"sessionFile": "/f"}})
      self.assertEqual(out[0]["event"], event)
      self.assertEqual(any(m["type"] == "prompt" for m in it.sent_), loaded)

  def test_dialogs_of_other_extensions_do_not_hang(self):
    it = link(agents.Pi)
    it.read({"type": "extension_ui_request", "id": "a", "method": "confirm", "title": "Sure?"})
    self.assertEqual(it.sent_[-1], {"type": "extension_ui_response", "id": "a", "cancelled": True})


class Conversation(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    state = mock.patch.object(voice, "CONFIG", Path(folder.name) / "state/settings.json")
    state.start()
    self.addCleanup(state.stop)
    session = mock.patch.object(voice, "SESSION", Path(folder.name) / "state/session.json")
    session.start()
    self.addCleanup(session.stop)
    self.voice = voice.Voice()
    self.out = []
    self.voice.emit = lambda event, **f: self.out.append((event, f))
    self.voice.agent = mock.Mock(spec=agents.Claude, session=None, name="claude", folder="/", permissions="auto")
    self.voice.agent.name = "claude"
    self.voice.agent.left_running.return_value = 0
    self.voice.mouth = mock.Mock(spec=voice.Mouth, busy=False)

  def test_words_that_are_no_answer_refuse_and_are_passed_on(self):
    self.voice.busy, self.voice.asks = True, ["r"]
    self.voice.said("put it in Downloads", self.voice.asks[0] if self.voice.asks else None)
    self.voice.agent.answer.assert_called_once_with("r", False, "put it in Downloads")

  def test_a_waiting_request_follows_without_a_pause(self):
    self.voice.busy, self.voice.state = True, "working"
    self.voice.agent.read = lambda event: [{"event": "done", "error": ""}, {"event": "turn"}]
    self.voice.on_agent(self.voice.agent, {})
    self.assertEqual((self.voice.busy, [event for event, _ in self.out]), (True, ["done"]))

  def test_stop_interrupts_a_task(self):
    self.voice.busy = True
    self.voice.said("Stop.", self.voice.asks[0] if self.voice.asks else None)
    self.voice.agent.interrupt.assert_called_once()
    self.voice.agent.prompt.assert_not_called()

  def test_agents_without_a_link_open_in_the_terminal(self):
    folder = str(voice.CONFIG.parent.parent)
    self.voice.settings.put(folder=folder)
    with tempfile.TemporaryDirectory() as runtime, mock.patch.object(voice, "RUNTIME", Path(runtime)), \
         mock.patch.object(voice, "default_agent", return_value="amp"), mock.patch.object(voice.subprocess, "Popen") as popen:
      self.voice.said("--help; rm x", self.voice.asks[0] if self.voice.asks else None)
      file, = Path(runtime).iterdir()
      self.assertEqual(file.read_text(), "--help; rm x\n")
      self.assertEqual(file.stat().st_mode & 0o777, 0o600)
      command, prompt = popen.call_args[0][0]
      self.assertEqual(command, "omarchy-agent-prompt")
      self.assertIn(str(file), prompt)
      self.assertNotIn("rm x", prompt)
      self.assertEqual(popen.call_args[1]["cwd"], folder)
      self.assertIn(("terminal", {"agent": "amp"}), self.out)
      self.voice.aloud = True
      self.voice.said("hello", self.voice.asks[0] if self.voice.asks else None)
      self.assertTrue(any("misheard" in f.read_text() for f in Path(runtime).iterdir()))

  def test_the_terminal_is_no_way_around_asking(self):
    self.voice.settings.put(permissions="manual")
    for name, there, what in (("amp", True, "cantask"), ("codex", False, "missing"), ("", True, "noagent")):
      with mock.patch.object(voice, "default_agent", return_value=name), mock.patch.object(voice.subprocess, "Popen") as popen, \
           mock.patch.object(agents.shutil, "which", return_value="/x" if there else None):
        self.voice.said("hello", self.voice.asks[0] if self.voice.asks else None)
      popen.assert_not_called()
      self.assertEqual(self.errors()[-1], what)

  def test_a_message_in_an_unknown_shape_is_skipped(self):
    self.voice.agent.read = mock.Mock(side_effect=AttributeError)
    self.voice.on_agent(self.voice.agent, {})
    self.assertEqual(self.errors(), [])

  def test_a_tap_listens_until_silence_and_a_hold_until_release(self):
    self.voice.listen = lambda: self.voice.become("listening")
    self.voice.finish = mock.Mock()
    with mock.patch.object(voice.time, "monotonic", side_effect=[10, 10.1, 20, 21]):
      self.voice.on_command({"do": "press"})
      self.voice.on_command({"do": "release"})
      self.voice.finish.assert_not_called()
      self.voice.become("idle")
      self.voice.on_command({"do": "press"})
      self.voice.on_command({"do": "release"})
    self.voice.finish.assert_called_once()

  def test_a_modifier_sends_after_a_hold_and_does_nothing_after_a_tap(self):
    self.voice.listen = lambda: self.voice.become("listening")
    self.voice.finish, self.voice.drop_recording = mock.Mock(), mock.Mock()
    with mock.patch.object(voice.time, "monotonic", side_effect=[10, 10.1, 20, 21]):
      self.voice.on_command({"do": "press", "modifier": True})
      self.voice.on_command({"do": "release"})
      self.voice.finish.assert_not_called()
      self.voice.drop_recording.assert_called_once()
      self.assertEqual(self.voice.state, "idle")
      self.voice.on_command({"do": "press", "modifier": True})
      self.voice.on_command({"do": "release"})
    self.voice.finish.assert_called_once()

  def test_closing_the_bubble_stops_everything_but_keeps_the_conversation(self):
    agent, self.voice.busy, self.voice.asks, self.voice.state = self.voice.agent, True, ["r"], "asking"
    self.voice.on_command({"do": "end"})
    agent.answer.assert_called_once_with("r", False, None)
    agent.interrupt.assert_called_once()
    agent.stop.assert_not_called()
    self.assertIs(self.voice.agent, agent)

  def spoken(self, text):
    self.voice.state = "transcribing"
    self.voice.on_transcribed(self.voice.take, text, "en", None)

  def listen(self):
    with mock.patch.object(voice, "default_dictation", return_value=""):
      self.voice.listen()

  def test_a_yes_counts_only_for_the_question_that_was_open(self):
    agent, self.voice.busy = self.voice.agent, True
    self.voice.asks = ["first"]
    self.listen()
    self.voice.asks = ["second"]
    self.spoken("yes")
    agent.answer.assert_not_called()
    agent.prompt.assert_not_called()
    self.assertIn("late", self.errors())
    self.voice.asks = []
    self.listen()
    self.voice.asks = ["second"]
    self.spoken("yes")
    agent.answer.assert_not_called()
    self.listen()
    self.spoken("yes")
    agent.answer.assert_called_once_with("second", True, None)

  def test_thanks_or_a_yes_in_another_language_leaves_the_question_open(self):
    agent, self.voice.busy, self.voice.asks = self.voice.agent, True, ["r"]
    for lang, said in (("da", "Tak."), ("da", "Mange tak"), ("da", "Yes."), ("en", "Tak."), ("en", "Thank you."), ("en", "ja"), ("es-MX", "ya"), ("vi", "Dạ")):
      agent.answer.reset_mock()
      self.out.clear()
      self.voice.asks = ["r"]
      self.voice.on_command({"do": "language", "lang": lang})
      self.listen()
      self.spoken(said)
      self.assertNotIn(True, [call.args[1] for call in agent.answer.call_args_list], (lang, said))
      if said != "Mange tak":
        agent.answer.assert_not_called()
        self.assertEqual((self.voice.asks, self.errors()[-1]), (["r"], "unclear"), (lang, said))
      agent.prompt.assert_not_called()
    self.voice.asks = ["r"]
    self.voice.on_command({"do": "language", "lang": "da"})
    self.listen()
    self.spoken("Ja tak.")
    agent.answer.assert_called_once_with("r", True, None)

  def test_a_late_stop_still_stops(self):
    agent, self.voice.busy = self.voice.agent, True
    self.listen()
    self.voice.asks = ["second"]
    self.spoken("stop")
    agent.answer.assert_called_once_with("second", False, None)
    agent.interrupt.assert_called_once()

  def test_a_locked_screen_hears_and_says_nothing(self):
    self.voice.aloud = True
    self.assertTrue(self.voice.speaks())
    self.voice.state, self.voice.recorder, take = "listening", mock.Mock(), self.voice.take
    recorder = self.voice.recorder
    self.voice.on_command({"do": "lock", "locked": True})
    recorder.terminate.assert_called_once()
    self.voice.on_recorded(take, b"\0" * 100, True)
    self.assertFalse(self.voice.speaks())
    self.voice.on_command({"do": "press"})
    self.assertEqual(self.voice.state, "idle")
    self.voice.state, take = "transcribing", self.voice.take
    self.voice.on_command({"do": "lock", "locked": True})
    self.voice.on_transcribed(take, "hello", "en", None)
    self.voice.agent.prompt.assert_not_called()
    self.voice.on_command({"do": "lock", "locked": False})
    self.assertTrue(self.voice.speaks())

  def test_locking_stops_the_dictation_app_and_deletes_the_recording_at_once(self):
    started, done = threading.Event(), []
    def dictation(path, stop):
      started.set()
      try:
        return safe.run(["sleep", "30"], 60, stop=stop)
      except safe.Stopped:
        done.append(Path(path).exists())
        raise
    self.voice.dictation = "voxtype"
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(voice, "RUNTIME", Path(folder)), \
        mock.patch.dict(voice.DICTATION, voxtype=dictation):
      self.voice.on_recorded(self.voice.take, b"\0" * 100, True)
      self.assertEqual(self.voice.state, "transcribing")
      self.assertTrue(started.wait(5))
      self.assertEqual(len(list(Path(folder).glob("omaracle-*.wav"))), 1)
      begun = time.monotonic()
      self.voice.on_command({"do": "lock", "locked": True})
      self.assertEqual(list(Path(folder).glob("omaracle-*.wav")), [])
      event = self.voice.events.get(timeout=5)
      self.assertLess(time.monotonic() - begun, 1)
      self.assertEqual(done, [False])
      self.voice.on_transcribed(*event[1:])
      self.voice.agent.prompt.assert_not_called()
      self.assertIsNone(self.voice.dictating)

  def test_a_recording_ends_in_time_also_when_the_microphone_gives_nothing(self):
    recorder = subprocess.Popen(["sleep", "30"], stdout=subprocess.PIPE)
    begun = time.monotonic()
    with mock.patch.object(voice, "LONGEST_S", 0.3):
      self.voice._record(recorder, 7)
    self.assertLess(time.monotonic() - begun, 3)
    self.assertIsNotNone(recorder.poll())
    self.assertEqual(self.voice.events.get_nowait(), ("recorded", 7, None, False))

  def test_a_recorder_that_ignores_sigterm_is_killed_after_lock_or_cancel(self):
    stubborn = [sys.executable, "-c", "import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); print(flush=True); time.sleep(60)"]
    for command in ({"do": "lock", "locked": True}, {"do": "cancel"}):
      self.voice.locked = False
      recorder = subprocess.Popen(stubborn, stdout=subprocess.PIPE)
      recorder.stdout.readline()
      self.voice.state, self.voice.recorder = "listening", recorder
      threading.Thread(target=self.voice._record, args=(recorder, self.voice.take), daemon=True).start()
      begun = time.monotonic()
      self.voice.on_command(command)
      self.assertIn(recorder, self.voice.ending)
      self.assertEqual(recorder.wait(5), -signal.SIGKILL)
      self.assertLess(time.monotonic() - begun, 4)
      while self.voice.ending and time.monotonic() - begun < 5:
        time.sleep(0.01)
      self.assertEqual(self.voice.ending, set())

  def test_a_recording_that_could_not_be_written_leaves_no_file(self):
    self.voice.dictation = "voxtype"
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(voice, "RUNTIME", Path(folder)), \
        mock.patch.object(voice.wave, "open", side_effect=OSError("disk full")):
      self.voice.on_recorded(self.voice.take, b"\0" * 100, True)
      self.assertEqual(list(Path(folder).iterdir()), [])
    self.assertEqual((self.out[-1], self.voice.state, self.voice.dictating), (("error", {"what": "dictation", "detail": "disk full"}), "idle", None))

  def test_superwhisper_cancels_only_its_own_transcription(self):
    stop = threading.Event()
    stop.set()
    for status, cancels in (({"session_id": 5, "phase": "transcribing"}, True), ({"session_id": 6, "phase": "recording"}, False),
                            ({"session_id": 5, "phase": "idle"}, False)):
      with mock.patch.object(safe, "run", return_value=mock.Mock(returncode=0, stdout='{"session_id": 5}', stderr="")) as run, \
          mock.patch.object(voice, "whisper", return_value=status), self.assertRaises(safe.Stopped):
        voice.superwhisper("x.wav", stop)
      self.assertEqual(mock.call(["superwhisper", "cancel"], 5) in run.call_args_list, cancels)

  def test_text_from_other_programs_never_answers_a_question(self):
    self.voice.busy, self.voice.asks, self.voice.state = True, ["r"], "asking"
    for text in ("yes", "no", "do it", "put it in Downloads"):
      self.voice.on_command({"do": "say", "text": text})
    self.voice.agent.answer.assert_not_called()
    self.voice.agent.prompt.assert_not_called()
    self.assertEqual((self.voice.asks, self.voice.state, self.out[-1][1]["what"]), (["r"], "asking", "typed"))
    self.voice.on_command({"do": "lock", "locked": True})
    self.voice.on_command({"do": "say", "text": "yes"})
    self.voice.on_command({"do": "answer", "id": "r", "allow": True})
    self.voice.agent.answer.assert_not_called()
    self.assertEqual(self.out[-1][1]["what"], "locked")
    self.voice.on_command({"do": "lock", "locked": False})
    self.voice.on_command({"do": "answer", "id": "r", "allow": True})
    self.voice.agent.answer.assert_called_once_with("r", True, None)

  def test_text_from_other_programs_asks_when_no_question_is_open(self):
    with mock.patch.object(self.voice, "said") as said:
      self.voice.on_command({"do": "say", "text": "what time is it"})
      said.assert_called_once_with("what time is it", None)
      self.voice.on_command({"do": "lock", "locked": True})
      self.voice.on_command({"do": "say", "text": "and the date"})
      said.assert_called_once()

  def test_a_dropped_recording_is_never_sent(self):
    self.voice.state, self.voice.recorder, take = "listening", mock.Mock(), self.voice.take
    self.voice.on_command({"do": "cancel"})
    self.voice.on_recorded(take, b"\0" * 100, True)
    self.assertEqual(self.voice.state, "idle")
    self.voice.agent.prompt.assert_not_called()

  def reply(self, *events):
    self.voice.busy, self.voice.state = True, "working"
    self.voice.agent.read = lambda event: [dict(event)]
    for event in events:
      self.voice.on_agent(self.voice.agent, event)

  def test_only_replies_to_spoken_words_are_read_aloud(self):
    self.reply({"event": "text", "text": "Hi."}, {"event": "done", "error": ""})
    self.voice.mouth.feed.assert_not_called()
    self.voice.aloud = True
    self.reply({"event": "text", "text": "Hi."}, {"event": "done", "error": ""})
    self.voice.mouth.feed.assert_called_once()
    self.voice.mouth.flush.assert_called_once()
    self.voice.on_command({"do": "mute"})
    self.reply({"event": "text", "text": "Hi."})
    self.voice.mouth.feed.assert_called_once()

  def test_a_question_read_aloud_shows_as_speaking(self):
    self.voice.aloud, self.voice.asks, self.voice.mouth.busy = True, ["r"], True
    self.voice.on_command({"do": "speak", "text": "May I?", "lang": "en"})
    self.voice.mouth.say.assert_called_once_with("May I?", "en")
    self.assertIn(("speaking", {}), self.out)

  def test_what_the_voice_does_not_speak_is_read_in_english(self):
    self.voice.aloud, self.voice.asks = True, ["r"]
    for lang, said in (("de", ("May I?", "en")), ("pt-BR", ("May I?", "en")), ("th", ("May I?", "en")), ("zh-TW", ("May I?", "en")),
                       ("fil", ("May I?", "en"))):
      self.voice.mouth.say.reset_mock()
      self.voice.on_command({"do": "speak", "text": "Darf ich?", "english": "May I?", "lang": lang})
      self.voice.mouth.say.assert_called_once_with(*said)

  def test_talking_silences_the_reply(self):
    self.voice.mouth.busy = True
    self.voice.agent = None
    with mock.patch.object(voice, "default_dictation", return_value="superwhisper"), \
         mock.patch.object(voice.shutil, "which", return_value="/usr/bin/superwhisper"), \
         mock.patch.object(voice, "whisper", side_effect=OSError), mock.patch.object(voice.subprocess, "Popen", side_effect=OSError):
      self.voice.on_command({"do": "press"})
    self.voice.mouth.hush.assert_called_once()

  ID = "69e29f46-ef53-45b8-844c-59c6da64ad22"

  def events(self, *events):
    """Claude's own events, read by a real Claude without its process."""
    it = agent()
    it.resume, it.session, it.folder = None, None, "/work"
    it.stop, it.finish, it.interrupt = mock.Mock(), mock.Mock(), mock.Mock()
    self.voice.agent = it
    for event in events:
      self.voice.on_agent(it, event)
    return it

  TURN = {"type": "system", "subtype": "init", "session_id": ID}
  TASK = {"type": "system", "subtype": "background_tasks_changed", "tasks": [{"task_id": "a"}]}
  DONE = {"type": "result", "subtype": "success"}

  def test_a_turn_of_its_own_counts_as_work_and_can_be_stopped(self):
    it = self.events(self.TURN, self.TASK, self.DONE)
    self.assertEqual((self.voice.state, self.voice.running), ("idle", 1))
    self.voice.on_agent(it, {**self.TASK, "tasks": []})
    self.voice.on_agent(it, self.TURN)
    self.assertEqual((self.voice.state, self.voice.running), ("working", 0))
    self.voice.said("stop", self.voice.asks[0] if self.voice.asks else None)
    it.interrupt.assert_called_once()

  def idle(self):
    waits = [voice.queue.Empty(), ("quit",)]
    self.voice.tell_settings = lambda: None
    self.voice._commands = lambda: None
    self.voice.used = voice.time.monotonic() - voice.IDLE_STOP_S - 1
    with mock.patch.object(self.voice.events, "get", side_effect=waits):
      self.voice.run()

  def test_idle_waits_for_the_background(self):
    self.events(self.TURN, self.TASK, self.DONE)
    self.idle()
    self.assertNotIn("forgotten", [event for event, _ in self.out])
    self.events(self.TURN, {**self.TASK, "tasks": []}, self.DONE)
    self.idle()
    self.assertIn(("forgotten", {"idle": True}), self.out)
    self.assertEqual(voice.Session.last("/work", "claude"), self.ID)

  def test_dropping_the_orb_ends_the_background_but_not_the_conversation(self):
    it = self.events(self.TURN, self.TASK, self.DONE)
    self.voice.on_command({"do": "end"})
    it.stop.assert_called_once()
    self.assertEqual(voice.Session.last("/work", "claude"), self.ID)

  def test_a_conversation_goes_on_until_a_new_one_or_too_late(self):
    self.events(self.TURN, self.DONE)
    self.assertIsNone(voice.Session.last("/other", "claude"))
    self.assertIsNone(voice.Session.last("/work", "codex"))
    with mock.patch.object(voice.time, "time", return_value=voice.time.time() + voice.RESUME_S + 1):
      self.assertIsNone(voice.Session.last("/work", "claude"))
    self.voice.on_command({"do": "new"})
    self.assertIsNone(voice.Session.last("/work", "claude"))
    for broken in ("{", "[]", "null", '{"id": "--x", "folder": "/work", "agent": "claude", "used": 0}'):
      voice.SESSION.write_text(broken)
      self.assertIsNone(voice.Session.last("/work", "claude"))

  def test_a_lost_conversation_starts_a_new_one_with_the_same_words(self):
    it = self.events(self.TURN)
    it.session = None
    it.resume, self.voice.busy, self.voice.prompted = self.ID, True, "hello"
    with mock.patch.object(agents, "start") as start:
      self.voice.on_agent(it, {"type": "result", "subtype": "error_during_execution", "is_error": True})
    start.assert_called_once_with("claude", self.voice.events, "auto", "/work", None)
    start.return_value.prompt.assert_called_once_with("hello")
    self.assertEqual(self.voice.state, "working")
    self.assertNotIn("done", [event for event, _ in self.out])

  def put(self, key, value):
    self.voice.on_command({"do": "set", "key": key, "value": value, "sample": "Hi.", "lang": "en"})

  def test_settings_are_saved_and_only_sensible_ones(self):
    self.put("voice", "Harper")
    self.put("speed", 1.25)
    for key, wrong in (("voice", 10), ("voice", True), ("speed", "fast"), ("permissions", "bypassPermissions"), ("folder", "Work"), ("nope", 1)):
      self.put(key, wrong)
    saved = voice.Settings()
    self.assertEqual((saved["voice"], saved["speed"], saved["permissions"]), ("Harper", 1.25, "auto"))
    self.assertNotIn("nope", saved.values)

  def test_hide_delay_only_takes_sensible_seconds(self):
    self.assertEqual(voice.Settings()["hideDelay"], 0)
    for value in (5, 10, 37, 3600, 0):
      self.put("hideDelay", value)
      self.assertEqual(voice.Settings()["hideDelay"], value)
    for value in (-1, 3601, 5.5, "5", True, None):
      self.put("hideDelay", value)
      self.assertEqual(voice.Settings()["hideDelay"], 0)

  def test_a_broken_settings_file_falls_back(self):
    voice.CONFIG.parent.mkdir(parents=True)
    for text in ("{", "[]", "null", '{"voice": 99, "muted": true}'):
      voice.CONFIG.write_text(text)
      self.assertEqual(voice.Settings()["voice"], "Harper")
    self.assertTrue(voice.Settings()["muted"])

  def test_a_settings_file_that_cannot_be_read_is_kept(self):
    voice.CONFIG.parent.mkdir(parents=True)
    voice.CONFIG.write_text('{"voice": 3,')
    self.put("speed", 1.5)
    self.assertEqual(voice.CONFIG.with_name("settings.json.broken").read_text(), '{"voice": 3,')
    self.assertEqual(json.loads(voice.CONFIG.read_text()), {"speed": 1.5})

  def test_a_full_disk_ends_nothing(self):
    with mock.patch.object(safe, "write", side_effect=OSError("full")), mock.patch.object(sys, "stderr"):
      self.put("speed", 1.5)
      voice.Session.keep(SimpleNamespace(session=self.ID, name="claude", folder="/work"))
    self.assertEqual(self.voice.settings["speed"], 1.5)

  def test_what_another_version_saved_stays(self):
    real = voice.CONFIG.parent / "dotfile"
    real.parent.mkdir(parents=True)
    real.write_text('{"voice": 3, "text": "newer", "newkey": "x"}')
    voice.CONFIG.symlink_to(real)
    self.voice.settings = voice.Settings()
    self.assertEqual(self.voice.settings["text"], "always")
    self.put("speed", 1.5)
    self.assertTrue(voice.CONFIG.is_symlink())
    self.assertEqual(json.loads(real.read_text()), {"voice": 3, "text": "newer", "newkey": "x", "speed": 1.5})

  def errors(self):
    return [f["what"] for event, f in self.out if event == "error"]

  def later(self, seconds):
    with mock.patch.object(voice.time, "monotonic", return_value=voice.time.monotonic() + seconds):
      self.voice.watch()

  def test_silence_is_said_once_and_ends_nothing(self):
    it = self.events(self.TURN)
    self.later(voice.SILENT_S - 1)
    self.assertEqual(self.errors(), [])
    self.later(voice.SILENT_S + 1)
    self.later(voice.SILENT_S + 2)
    self.assertEqual(self.errors(), ["silent"])
    it.stop.assert_not_called()

  def test_a_running_tool_may_take_longer(self):
    it = self.events(self.TURN, {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t", "name": "Bash", "input": {}}]}})
    self.later(voice.SILENT_S + 1)
    self.assertEqual(self.errors(), [])
    self.voice.on_agent(it, {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t"}]}})
    self.later(voice.SILENT_S + 1)
    self.assertEqual(self.errors(), ["silent"])

  def test_a_question_waits_for_the_user(self):
    self.events(self.TURN)
    self.voice.asks = ["r"]
    self.later(voice.SILENT_TOOL_S + 1)
    self.assertEqual(self.errors(), [])

  def test_an_agent_that_ignores_stop_is_ended_but_not_the_conversation(self):
    it = self.events(self.TURN)
    self.voice.said("stop", self.voice.asks[0] if self.voice.asks else None)
    self.later(voice.STOP_S + 1)
    it.stop.assert_called_once()
    self.assertEqual((self.errors(), self.voice.state), (["stuck"], "idle"))
    self.assertEqual(voice.Session.last("/work", "claude"), self.ID)

  def test_an_agent_that_stops_is_left_running(self):
    it = self.events(self.TURN)
    self.voice.said("stop", self.voice.asks[0] if self.voice.asks else None)
    self.voice.on_agent(it, self.DONE)
    self.voice.on_agent(it, self.TURN)
    self.later(voice.STOP_S + 1)
    it.stop.assert_not_called()

  def test_a_voice_that_fails_is_said_once_and_the_text_shows(self):
    self.voice.aloud = True
    self.voice.mouth.process = None
    self.voice.on_mouth(None, {"gone": True, "failed": True})
    self.reply({"event": "text", "text": "Hi."}, {"event": "done", "error": ""}, {"event": "done", "error": ""})
    self.assertIn(("text", {"text": "Hi.", "aloud": False}), self.out)
    self.assertEqual(self.errors(), ["speech"])
    self.voice.on_command({"do": "settings"})
    self.voice.mouth.start.assert_called_once()
    self.assertTrue(self.voice.speaks())

  def test_picking_a_voice_plays_a_sample(self):
    self.put("voice", "Alfie")
    self.voice.mouth.say.assert_called_once_with("Hi.", "en")

  def test_always_reads_typed_requests_and_never_mutes(self):
    self.put("aloud", "always")
    self.assertTrue(self.voice.speaks())
    self.put("aloud", "never")
    self.assertFalse(self.voice.speaks())
    self.voice.on_command({"do": "mute"})
    self.assertTrue(self.voice.speaks())

  def test_text_says_whether_it_is_read_aloud(self):
    for aloud, installed, expected in ((False, True, False), (True, False, False), (True, True, True)):
      self.out.clear()
      self.voice.aloud, self.voice.mouth.installed.return_value = aloud, installed
      self.reply({"event": "text", "text": "Hi."})
      self.assertIn(("text", {"text": "Hi.", "aloud": expected}), self.out)

  def test_permissions_reach_a_running_agent(self):
    self.put("permissions", "manual")
    self.voice.agent.permit.assert_called_once_with("manual")

  def test_to_allow_everything_takes_its_own_confirmation(self):
    before = voice.Settings()["permissions"]
    self.voice.asks = ["a", "b"]
    never = {"do": "set", "key": "permissions", "value": "never"}
    for command in (never, {**never, "confirmed": "yes"}):
      self.voice.on_command(command)
    self.voice.on_command({"do": "lock", "locked": True})
    self.voice.on_command({**never, "confirmed": True})
    self.voice.on_command({"do": "lock", "locked": False})
    self.voice.agent.permit.assert_not_called()
    self.assertEqual(voice.Settings()["permissions"], before)
    self.voice.on_command({**never, "confirmed": True})
    self.voice.agent.permit.assert_called_once_with("never")
    self.assertEqual(voice.Settings()["permissions"], "never")
    # What was already asked is not answered by it.
    self.voice.agent.answer.assert_not_called()
    self.assertEqual(self.voice.asks, ["a", "b"])

  def test_allow_is_for_the_one_request_shown(self):
    self.voice.asks = ["a", "b"]
    self.voice.on_command({"do": "answer", "id": "a", "allow": True})
    self.voice.agent.answer.assert_called_once_with("a", True, None)
    self.assertEqual(self.voice.asks, ["b"])
    self.assertNotEqual(voice.Settings()["permissions"], "never")

  def test_a_new_folder_starts_a_new_agent_once_the_old_one_is_done(self):
    old, new = self.voice.agent, str(voice.CONFIG.parent)
    self.put("folder", new)
    old.folder = "/elsewhere"
    with mock.patch.object(voice, "default_agent", return_value="claude"), mock.patch.object(agents, "start") as start:
      self.voice.busy = True
      self.voice.said("and this too", self.voice.asks[0] if self.voice.asks else None)
      old.stop.assert_not_called()
      self.voice.busy = False
      self.voice.said("hello", self.voice.asks[0] if self.voice.asks else None)
      old.stop.assert_called_once()
      start.assert_called_once_with("claude", self.voice.events, "auto", new, None)

  def test_a_chosen_agent_and_dictation_app_go_before_the_defaults(self):
    self.put("agent", "codex")
    self.put("dictation", "voxtype")
    with mock.patch.object(voice, "default_agent", return_value="claude"), mock.patch.object(voice, "default_dictation", return_value="hex"), \
         mock.patch.object(agents, "trouble", return_value=""), mock.patch.object(agents, "start") as start, \
         mock.patch.object(voice.shutil, "which", return_value=None):
      for chosen in ("codex", ""):
        self.put("agent", chosen)
        self.voice.busy = False
        self.voice.said("hello", self.voice.asks[0] if self.voice.asks else None)
        self.assertEqual(start.call_args[0][0], chosen or "claude")
      for chosen in ("voxtype", ""):
        self.put("dictation", chosen)
        self.voice.listen()
        self.assertEqual(self.voice.dictation, chosen or "hex")

  def test_unknown_agents_and_dictation_apps_are_not_saved(self):
    for key in ("agent", "dictation"):
      for value in ("nope", None, ["claude"]):
        self.put(key, value)
        self.assertEqual(self.voice.settings[key], "")

  def test_the_settings_tell_the_choice_the_default_and_what_is_installed(self):
    with mock.patch.object(voice, "default_agent", return_value="claude"), mock.patch.object(voice, "default_dictation", return_value="hex"), \
         mock.patch.object(voice.shutil, "which", side_effect=lambda name: name if name in ("codex", "claude", "hex") else None):
      self.put("agent", "codex")
    told = [f for event, f in self.out if event == "settings"][-1]
    self.assertEqual((told["agent"], told["using"], told["dictation"]), ("codex", "codex", ""))
    self.assertEqual(told["defaults"], {"agent": "claude", "dictation": "hex"})
    self.assertEqual(told["choices"], {"agent": ["claude", "codex"], "dictation": ["hex"]})

  def test_a_chosen_agent_is_also_the_one_in_the_terminal(self):
    self.put("agent", "codex")
    with tempfile.TemporaryDirectory() as runtime, mock.patch.object(voice, "RUNTIME", Path(runtime)), \
         mock.patch.object(agents, "trouble", return_value="missing"), mock.patch.object(voice.subprocess, "Popen") as popen:
      self.voice.said("hello", self.voice.asks[0] if self.voice.asks else None)
    self.assertEqual(popen.call_args[0][0][:4], ["omarchy-agent", "--agent", "codex", "--prompt"])

  def test_dictation_that_cannot_be_used_says_why(self):
    for name, installed, what in (("", True, "nodictation"), ("voxtype", False, "missing"), ("other", True, "otherdictation")):
      self.out.clear()
      with mock.patch.object(voice, "default_dictation", return_value=name), \
           mock.patch.object(voice.shutil, "which", return_value="/x" if installed else None):
        self.voice.on_command({"do": "press"})
      self.assertEqual(self.out, [("error", {"what": what, "detail": name})])
      self.assertEqual(self.voice.state, "idle")


class Safe(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)

  def test_files_are_private_and_links_are_not_followed(self):
    other, file = self.folder / "other", self.folder / "file"
    other.write_text("mine")
    file.symlink_to(other)
    safe.write(file, "new")
    self.assertEqual((other.read_text(), file.read_text(), file.is_symlink()), ("mine", "new", False))
    self.assertEqual(file.stat().st_mode & 0o777, 0o600)
    self.assertEqual(len(list(self.folder.iterdir())), 2)

  def test_only_ordinary_files_of_a_sensible_size_are_read(self):
    file, pipe = self.folder / "file", self.folder / "pipe"
    file.write_text("x" * 11)
    os.mkfifo(pipe)
    self.assertEqual(safe.read(file, 11), "x" * 11)
    for path in (file, pipe):
      with self.assertRaises(ValueError):
        safe.read(path, 10)
    for text in ("[" * 60000, "[]", "{"):
      file.write_text(text)
      with self.assertRaises(ValueError):
        safe.read_object(file)

  def test_lines_that_are_too_long_are_left_out(self):
    file = self.folder / "file"
    file.write_text("a\n" + "b" * 25 + "\nc\nlast")
    with open(file) as pipe:
      self.assertEqual(list(safe.lines(pipe, 10)), ["a\n", "c\n", "last"])

  def test_commands_end_in_time_and_print_only_so_much(self):
    done = safe.run(["sh", "-c", "echo out; echo err >&2; exit 3"], 5)
    self.assertEqual((done.returncode, done.stdout, done.stderr), (3, "out\n", "err\n"))
    started = time.monotonic()
    for command, why in (("sleep 30 & sleep 30", "too long"), ("yes", "too much"), ("exec >&- 2>&-; sleep 30", "too long")):
      with self.assertRaisesRegex(RuntimeError, why):
        safe.run(["sh", "-c", command], 0.3, 1000)
    self.assertLess(time.monotonic() - started, 5)

  def test_a_command_ends_at_once_when_stopped(self):
    stop = threading.Event()
    threading.Timer(0.2, stop.set).start()
    started = time.monotonic()
    with self.assertRaises(safe.Stopped):
      safe.run(["sh", "-c", "sleep 30 & sleep 30"], 60, stop=stop)
    self.assertLess(time.monotonic() - started, 2)


class Process(unittest.TestCase):
  def claude(self, script):
    events = queue.Queue()
    with mock.patch.object(agents.Claude, "command", return_value=["sh", "-c", script]):
      it = agents.Claude("claude", events, "auto", "/")
    self.addCleanup(lambda: it.process.stdin.close())
    return it, events

  def wait(self, it, seconds):
    end = time.monotonic() + seconds
    while not it.ended and time.monotonic() < end:
      time.sleep(0.02)
    self.assertTrue(it.ended)

  def test_what_ignores_a_stop_is_ended_with_its_children(self):
    it, events = self.claude("trap '' TERM; sleep 60 & echo '{\"pid\": '$!'}'; wait; sleep 60")
    child = events.get(timeout=5)[2]["pid"]
    it.finish()
    self.wait(it, 5)
    with self.assertRaises(ProcessLookupError):
      os.kill(child, 0)

  def test_no_signal_after_it_has_ended(self):
    it, events = self.claude("exit 0")
    self.assertEqual(events.get(timeout=5)[0], "gone")
    self.wait(it, 5)
    with mock.patch.object(voice.os, "killpg") as kill:
      it.stop()
      it.finish()
    kill.assert_not_called()

  def test_what_is_too_long_to_show_is_refused(self):
    it = agent()
    ask = it.read({"type": "control_request", "request_id": "r", "request": {
      "subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": "x" * (safe.TEXT + 1)}}})
    self.assertEqual(ask, [])
    self.assertEqual(it.sent[-1]["response"]["response"]["behavior"], "deny")

  def test_never_allows_without_a_question(self):
    it = agent()
    it.permissions = "never"
    for command in ("rm old.txt", "x" * (safe.TEXT + 1)):
      self.assertEqual(it.read({"type": "control_request", "request_id": "r", "request": {
        "subtype": "can_use_tool", "tool_name": "Bash", "input": {"command": command}}}), [])
      self.assertEqual(it.sent[-1]["response"]["response"], {"behavior": "allow", "updatedInput": {"command": command}})

  def test_never_starts_claude_in_auto_mode(self):
    for permissions, mode in (("never", "auto"), ("auto", "auto"), ("manual", "manual")):
      command = agents.Claude.command(permissions)
      self.assertEqual(command[command.index("--permission-mode") + 1], mode)

  def test_leaving_never_starts_an_agent_again_only_when_it_has_to(self):
    it = agent()
    for began, then, again in (("auto", "auto", False), ("auto", "manual", True), ("manual", "auto", True), ("manual", "manual", False)):
      it.began = began
      agents.Agent.permit(it, "never")
      self.assertEqual(it.permissions, "never")
      agents.Agent.permit(it, then)
      self.assertEqual(it.permissions != then, again)

  def test_the_backend_cleans_up_when_the_shell_ends_it(self):
    with tempfile.TemporaryDirectory() as folder:
      env = {**os.environ, "XDG_CONFIG_HOME": folder, "XDG_STATE_HOME": folder, "XDG_DATA_HOME": folder, "XDG_RUNTIME_DIR": folder}
      old, recent = Path(folder) / "omaracle-old.wav", Path(folder) / "omaracle-new.wav"
      old.touch()
      recent.touch()
      os.utime(old, (0, 0))
      process = subprocess.Popen([sys.executable, "-B", voice.__file__], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
      with process:
        while '"settings"' not in process.stdout.readline():
          pass
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(5), 0)
      self.assertEqual((old.exists(), recent.exists()), (False, True))


class Dictation(unittest.TestCase):
  def heard(self, backend, code=0, out="", err=""):
    with mock.patch.object(safe, "run", return_value=mock.Mock(returncode=code, stdout=out, stderr=err)):
      return backend("x.wav", threading.Event())[0]

  def test_voxtype_prints_about_the_file_first(self):
    head = 'Loading audio file: "x.wav"\nAudio format: 16000 Hz, 1 channel(s), Int\nProcessing 32000 samples (2.00s)...\n\n'
    self.assertEqual(self.heard(voice.voxtype, out=head + "Open the\nbrowser.\n"), "Open the browser.")
    for nothing in ("", "\n", "[BLANK_AUDIO]\n", " (wind) [music]\n"):
      self.assertEqual(self.heard(voice.voxtype, out=head + nothing), "")

  def test_hex_fails_when_there_is_no_speech(self):
    self.assertEqual(self.heard(voice.hex_, 4, "", "hex: no speech was heard in the file; nothing to print\n"), "")

  def test_failures_say_why(self):
    with self.assertRaisesRegex(RuntimeError, "^Error: Model not found"):
      self.heard(voice.voxtype, 1, "Loading\n", "INFO Using local\nError: Model not found\n  - a\n")
    with self.assertRaisesRegex(RuntimeError, "^hex: `x` isn't downloaded"):
      self.heard(voice.hex_, 1, "", "hex: `x` isn't downloaded\n")


class Shortcuts(unittest.TestCase):
  HOLD = ('o.bind_hold("SUPER + Super_R", "Omaracle", "omarchy-shell omaracle hold", '
          'nil, "omarchy-shell omaracle release", { ignore_mods = true, non_consuming = true })\n')
  PRESS = ('o.bind_hold("SUPER + ALT + A", "Omaracle", "omarchy-shell omaracle press", '
           'nil, "omarchy-shell omaracle release")\n')

  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.file = Path(folder.name) / "bindings.lua"
    self.file.write_text("-- mine\n" + self.PRESS)
    self.errors = ""
    patches = mock.patch.multiple(shortcuts, BINDINGS=self.file, hyprctl=self.hyprctl)
    patches.start()
    self.addCleanup(patches.stop)

  def hyprctl(self, *args):
    if args == ("configerrors",):
      return self.errors if "F9" in self.file.read_text() else ""
    if args != ("-j", "binds"):
      return ""
    binds = [{"modmask": 64, "key": "K", "keycode": 0, "description": "Keybindings"},
             {"modmask": 64, "key": "", "keycode": 10, "description": "Switch to workspace 1"},
             {"modmask": 65, "key": "comma", "keycode": 0, "description": "Dismiss"}]
    for line in self.file.read_text().splitlines():
      found = shortcuts.LINE.match(line)
      if found:
        mask, key = shortcuts.split(found[3])
        code = int(key[5:]) if key.startswith("code:") else 0
        binds.append({"modmask": mask, "key": "" if code else key, "keycode": code, "description": shortcuts.NAME})
        binds.append({**binds[-1], "release": True, "description": ""})
    return json.dumps([{"submap": "", "release": False, **bind} for bind in binds])

  def test_lines_are_added_as_the_readme_writes_them(self):
    self.assertEqual(shortcuts.changed("", "SUPER + Super_R"), self.HOLD)
    self.assertEqual(shortcuts.changed("", "SUPER + ALT + A"), self.PRESS)
    readme = (Path(__file__).parent.parent / "README.md").read_text()
    self.assertIn(self.HOLD, readme)
    self.assertIn(self.PRESS, readme)

  def test_only_the_keys_change(self):
    text = "-- mine\n" + self.HOLD.replace("\"Omaracle\"", "\"Talk\"") + "o.bind('F1', 'x', 'y')\n"
    self.assertEqual(shortcuts.changed(text, "CTRL + Control_R"), text.replace("SUPER + Super_R", "CTRL + Control_R"))
    self.assertEqual(shortcuts.changed(text, ""), "-- mine\no.bind('F1', 'x', 'y')\n")

  def test_one_shortcut_is_left(self):
    for text in (self.HOLD + self.PRESS, self.PRESS + self.HOLD, self.HOLD, self.PRESS):
      self.assertEqual(shortcuts.changed(text + "-- end\n", "SUPER + Super_R"), self.HOLD + "-- end\n")
      self.assertEqual(shortcuts.changed(text + "-- end\n", "SUPER + ALT + A"), self.PRESS + "-- end\n")

  def test_all_keys_written_by_hand_are_shown(self):
    self.file.write_text(self.HOLD + self.PRESS)
    self.assertEqual(shortcuts.show(), {"keys": "Right Super, Super + Alt + A"})

  def test_lines_of_another_shape_are_left_alone(self):
    with self.assertRaises(shortcuts.Refused):
      shortcuts.changed('o.bind("F9", "x", "omarchy-shell omaracle press")\n', "F10")
    self.assertIn("F10", shortcuts.changed("-- " + self.PRESS, "F10"))

  def test_keys_in_use_are_refused_by_name(self):
    before = self.file.read_text()
    for keys, what in (("SUPER + K", "Keybindings"), ("SUPER + code:10", "Switch to workspace 1"),
                       ("SUPER + SHIFT + code:59", "Dismiss")):
      with self.assertRaises(shortcuts.Refused) as refused:
        shortcuts.change(keys)
      self.assertEqual(refused.exception.detail, what)
    self.assertEqual(self.file.read_text(), before)

  def test_nothing_but_keys_gets_into_the_file(self):
    for keys in ('F9", os.exit())--', "SUPER + ", "F9\n"):
      with self.assertRaises(shortcuts.Refused):
        shortcuts.change(keys)

  def test_a_link_stays_a_link(self):
    real = self.file.rename(self.file.with_name("dotfile"))
    self.file.symlink_to(real)
    shortcuts.change("SUPER + F8")
    self.assertTrue(self.file.is_symlink())
    self.assertIn("SUPER + F8", real.read_text())

  def test_an_error_brings_the_old_keys_back(self):
    before, self.errors = self.file.read_text(), "bindings.lua:2: bad"
    with self.assertRaises(shortcuts.Refused):
      shortcuts.change("F9")
    self.assertEqual(self.file.read_text(), before)

  def test_changes_made_at_the_same_time_stay(self):
    before = self.file.read_text()
    self.file.write_text(before + "-- theirs\n")
    with self.assertRaises(shortcuts.Refused):
      shortcuts.write("ours\n", before)
    self.assertEqual(self.file.read_text(), before + "-- theirs\n")

  def test_the_file_keeps_its_permissions(self):
    for mode in (0o600, 0o644):
      self.file.chmod(mode)
      shortcuts.change("SUPER + F8" if mode == 0o600 else "SUPER + F9")
      self.assertEqual(self.file.stat().st_mode & 0o777, mode)

  def test_labels(self):
    for keys, shown in (("SUPER + Super_R", "Right Super"), ("CTRL + Control_L", "Left Ctrl"), ("ALT + SUPER + a", "Super + Alt + A"),
                        ("SUPER + code:19", "Super + 0"), ("F9", "F9")):
      self.assertEqual(shortcuts.label(keys), shown)


class Speech(unittest.TestCase):
  def test_sentences_are_handed_over_as_they_end(self):
    mouth, said = voice.Mouth(None, {}), []
    mouth.say = lambda text, lang: said.append(text.strip())
    for delta in ("One is", " done. Two", " costs 3.5 euros", ". "):
      mouth.feed(delta, "en")
    mouth.feed("Three", "en")
    self.assertEqual(said, ["One is done.", "Two costs 3.5 euros."])
    mouth.flush("en")
    self.assertEqual(said[-1], "Three")

  def test_markup_is_not_read(self):
    self.assertEqual(voice.spoken("**See** [the docs](https://a.b) or https://x.y/z\n```\ncode\n```"), "See the docs or a link")

  def test_file_names_are_always_said_the_same_way(self):
    for text, said in (("I left old.txt where it is.", "I left old dot T X T where it is."),
                       ("Saved as `shopping_list.txt`.", "Saved as shopping list dot T X T."),
                       ("It's in ~/Documents/desk/notes.md.", "It's in notes dot M D."),
                       ("Look in ~/.config/hypr.", "Look in hypr."),
                       ("Edit src/main.py and my_file_v2.tar.gz", "Edit main dot P Y and my file v2 dot tar dot G Z"),
                       ("settings.json and ~/.bashrc", "settings dot json and dot bashrc"),
                       ("It took 3.5 seconds, e.g. twice, and/or 24/7...and more.", "It took 3.5 seconds, e.g. twice, and/or 24/7...and more.")):
      self.assertEqual(voice.spoken(text), said)
    self.assertEqual(voice.spoken("Die Datei alt.txt ist weg.", "de"), "Die Datei alt Punkt T X T ist weg.")
    self.assertEqual(voice.spoken("notes.mdを消しました。", "ja"), "notes ドット M Dを消しました。")
    self.assertEqual(voice.spoken("Voir https://example.org/a", "fr"), "Voir un lien")

  def test_sentences_end_in_other_scripts_too(self):
    for text, first in (("終わりました。次は？", "終わりました。"), ("काम हो गया। और कुछ?", "काम हो गया।"), ("هل انتهيت؟ نعم", "هل انتهيت؟")):
      self.assertEqual(text[:voice.SENTENCE.search(text).end()].strip(), first)

  def test_parts_keep_every_word_and_stay_short(self):
    text = "Well, this goes on and on without a full stop, " * 12
    parts = speaker.parts(text, True)
    self.assertEqual("".join(parts).replace(" ", ""), text.replace(" ", ""))
    self.assertLessEqual(max(map(len, parts)), speaker.MOST)
    self.assertEqual(speaker.parts("... !", True), [])

  def test_speed_becomes_a_duration_delta(self):
    self.assertEqual(speaker.delta(1.0), 0.0)
    self.assertAlmostEqual(speaker.delta(0.8), 0.25)
    self.assertEqual(speaker.delta(0.5), 1.0)
    self.assertEqual(speaker.delta(2.0), -0.5)
    self.assertAlmostEqual(speaker.delta(1.25), -0.2)
    self.assertAlmostEqual(speaker.delta(1.5), -1 / 3)


if __name__ == "__main__":
  unittest.main()


class VoiceName(unittest.TestCase):
  def test_valid_names(self):
    for name in ("Harper", "Alfie", "Captain Silas Blackwater", "A B_c-d", "x" * 64):
      self.assertTrue(voice.valid_voice(name), name)

  def test_invalid_names(self):
    for name in (None, 3, True, "", "Harper!", "x" * 65, "Héllo"):
      self.assertFalse(voice.valid_voice(name), name)


class VoiceMigration(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.path = Path(folder.name) / "settings.json"
    patch = mock.patch.object(voice, "CONFIG", self.path)
    patch.start()
    self.addCleanup(patch.stop)

  def test_int_voice_is_migrated(self):
    self.path.write_text('{"voice": 2}')
    self.assertEqual(voice.Settings()["voice"], voice.OLD_INDEX[2])

  def test_out_of_range_int_falls_back(self):
    self.path.write_text('{"voice": 99}')
    self.assertEqual(voice.Settings()["voice"], "Harper")

  def test_string_voice_is_kept(self):
    self.path.write_text('{"voice": "Alfie"}')
    self.assertEqual(voice.Settings()["voice"], "Alfie")


class SpeechVoices(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    root = Path(folder.name) / "phonon-13.3m-en"
    (root / "voices").mkdir(parents=True)
    for name in ("Alfie", "Harper"):
      (root / "voices" / (name + ".safetensors")).write_bytes(b"x")
    (root / "voices.json").write_text(json.dumps([{"name": "Alfie", "gender": "male", "locale": "en-gb"}]))
    patch = mock.patch.object(voice, "SPEECH", Path(folder.name))
    patch.start()
    self.addCleanup(patch.stop)

  def test_voices_are_scanned(self):
    self.assertEqual(voice.speech_voices(), [{"name": "Alfie", "gender": "male", "locale": "en-gb"}, {"name": "Harper", "gender": None, "locale": None}])

  def test_the_default_voice_is_always_there(self):
    directory = Path(voice.SPEECH) / "phonon-13.3m-en" / "voices"
    for path in directory.glob("*.safetensors"):
      path.unlink()
    self.assertEqual(voice.speech_voices(), [{"name": "Harper", "gender": None, "locale": None}])


class AutoListenLive(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    state = mock.patch.object(voice, "CONFIG", Path(folder.name) / "state/settings.json")
    state.start()
    self.addCleanup(state.stop)
    session = mock.patch.object(voice, "SESSION", Path(folder.name) / "state/session.json")
    session.start()
    self.addCleanup(session.stop)
    self.voice = voice.Voice()
    self.out = []
    self.voice.emit = lambda event, **f: self.out.append((event, f))
    self.voice.agent = mock.Mock(spec=agents.Claude, session=None, name="claude", folder="/", permissions="auto")
    self.voice.agent.left_running.return_value = 0
    self.voice.mouth = mock.Mock(spec=voice.Mouth, busy=False)

  def test_mic_windows_are_off_by_default(self):
    self.assertFalse(self.voice.settings["autoListen"])
    self.assertFalse(self.voice.settings["liveListen"])
    self.assertEqual(self.voice.settings["answerMode"], "hold")
    for bad in (1, "true", None):
      self.assertFalse(voice.valid_auto_listen(bad), bad)
      self.assertFalse(voice.valid_live_listen(bad), bad)

  def test_only_a_reply_ending_in_a_question_opens_a_window(self):
    self.voice.settings.put(autoListen=True)
    self.voice.schedule_listen = mock.Mock()
    self.voice.open_answer_window_for_reply("All done. Would you like tea?")
    self.assertTrue(self.voice.answer_window)
    self.voice.schedule_listen.assert_called_once()
    self.voice.answer_window = False
    self.voice.schedule_listen.reset_mock()
    self.voice.open_answer_window_for_reply("Would you like tea? It is ready now.")
    self.assertFalse(self.voice.answer_window)
    self.voice.schedule_listen.assert_not_called()
    self.voice.open_answer_window_for_reply("The file is saved.")
    self.assertFalse(self.voice.answer_window)

  def test_done_opens_a_window_only_for_this_turns_question(self):
    self.voice.settings.put(autoListen=True)
    self.voice.schedule_listen = mock.Mock()
    self.voice.busy, self.voice.state = True, "working"
    self.voice.agent.read = lambda event: [{"event": "text", "text": "Earlier question? "},
                                           {"event": "text", "text": "All done now."},
                                           {"event": "done", "error": ""}]
    self.voice.on_agent(self.voice.agent, {})
    self.assertFalse(self.voice.answer_window)
    self.assertEqual(self.voice.last_reply, "")
    self.voice.busy, self.voice.state = True, "working"
    self.voice.agent.read = lambda event: [{"event": "text", "text": "Ready?"}, {"event": "done", "error": ""}]
    self.voice.on_agent(self.voice.agent, {})
    self.assertTrue(self.voice.answer_window)

  def test_live_listening_needs_opt_in_and_an_unlocked_unmuted_voice(self):
    self.voice.set_live_listening(True)
    self.assertFalse(self.voice.live_listening)
    self.voice.settings.put(liveListen=True)
    self.voice.set_live_listening(True)
    self.assertTrue(self.voice.live_listening)
    self.voice.locked = True
    self.voice.set_live_listening(True)
    self.assertFalse(self.voice.live_listening)
    self.voice.locked = False
    self.voice.settings.put(muted=True)
    self.voice.set_live_listening(True)
    self.assertFalse(self.voice.live_listening)

  def test_lock_clears_windows(self):
    self.voice.answer_window = True
    self.voice.live_listening = True
    self.voice.on_command({"do": "lock", "locked": True})
    self.assertFalse(self.voice.answer_window)
    self.assertFalse(self.voice.live_listening)

  def test_permission_command_words(self):
    self.assertEqual(voice.permission_command("allow"), "allow")
    self.assertEqual(voice.permission_command("yes"), "allow")
    self.assertEqual(voice.permission_command("no"), "deny")
    self.assertEqual(voice.permission_command("stop"), "cancel")
    self.assertIsNone(voice.permission_command("put it in Downloads"))
