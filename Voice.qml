pragma Singleton
import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  readonly property string directory: decodeURIComponent(String(Qt.resolvedUrl(".")).replace(/^file:\/\//, ""))

  property bool opened: false
  property bool reading: false
  property bool hovered: false
  property color listenColor: Commons.Color.accent
  signal word()
  property string phase: "idle"
  property real level: 0
  property string you: ""
  property string reply: ""
  property string step: ""
  property string notice: ""
  property var asks: []
  property bool streaming: false
  property bool holding: false
  property bool speaking: false
  property bool canSpeak: false
  property bool muted: false
  property var settings: ({})
  property bool setting: false
  property bool recording: false
  property var waiting: []
  property bool locked: false
  property bool dragging: false
  property bool resizing: false
  // One on each screen's bar.
  property int widgets: 0

  readonly property var ask: asks.length > 0 ? asks[0] : null
  readonly property string orbMode: (phase === "working" || phase === "idle") && (streaming || speaking) ? "speaking" : phase === "transcribing" ? "working" : phase

  // Open and idle: nothing is left to show, so the orb can hide itself again.
  readonly property bool canHide: opened && !locked && phase === "idle" && ask === null
    && !reading && notice === "" && !hovered && !setting
    && !recording && !holding && !speaking && !streaming
    && !dragging && !resizing

  Timer {
    id: orbHideTimer
    interval: Number(root.settings.hideDelay || 0) * 1000
    running: root.canHide && Number(root.settings.hideDelay || 0) > 0
    repeat: false
    onTriggered: root.opened = false
  }

  function open() {
    opened = true
    if (settings.liveListen === true && !setting) tell({ do: "live", enabled: true })
  }
  function end() {
    tell({ do: "end" })
    opened = false
  }
  function close() {
    tell({ do: "live", enabled: false })
    if (phase === "listening") tell({ do: "cancel" })
    if (speaking) tell({ do: "hush" })
    opened = false
  }
  onOpenedChanged: {
    if (!opened) {
      reading = false
      setting = false
      tell({ do: "live", enabled: false })
    } else if (settings.liveListen === true && !setting) {
      tell({ do: "live", enabled: true })
    }
  }
  // While the settings are open the microphone stays off, live mode or not.
  onSettingChanged: {
    if (setting) tell({ do: "live", enabled: false })
    else if (opened && settings.liveListen === true) tell({ do: "live", enabled: true })
  }
  onNoticeChanged: if (notice !== "") reading = true

  function showSettings() {
    tell({ do: "settings" })
    open()
    setting = true
  }

  function talk() { press(); release() }
  function toggle() { opened ? close() : talk() }

  // Behind a locked screen nothing is recorded or read aloud.
  onLockedChanged: {
    if (locked) { holding = false; heldLong.stop() }
    if (backend.ready) tell({ do: "lock", locked: locked })
  }

  // Turned off, the plugin must not go on listening or working. Without a screen there is no bar either, and work goes on.
  readonly property bool off: widgets === 0 && Quickshell.screens.some(function(s) { return s.name !== "" && s.name !== "FALLBACK" })
  Timer {
    interval: 5000
    running: root.off
    onTriggered: {
      root.opened = false
      root.holding = false
      root.waiting = []
      // What is said from now on waits for a new one instead of going to this one as it ends.
      backend.ready = false
      backend.running = false
    }
  }

  function tell(command) {
    if (backend.ready) {
      backend.write(JSON.stringify(command) + "\n")
      return
    }
    if (waiting.length < 50) waiting = waiting.concat([command])
    backend.running = true
  }

  function press() {
    if (locked) return
    notice = ""
    open()
    tell({ do: "press" })
  }
  function hold() {
    if (locked) return
    notice = ""
    holding = true
    tell({ do: "press", modifier: true })
    if (!opened) heldLong.restart()
  }
  function release() {
    holding = false
    heldLong.stop()
    tell({ do: "release" })
  }
  function say(text) {
    open()
    tell({ do: "say", text: text })
  }

  function stepKey(verb) {
    var known = ["run", "read", "write", "edit", "delete", "search", "web", "subtask"]
    return "step." + (known.indexOf(verb) >= 0 ? verb : "tool")
  }
  function stepText(verb, what) { return strings.t(stepKey(verb)).arg(what) }
  // Read aloud in the languages the voice doesn't speak.
  function english(key) { return String(strings.englishStrings[key] || "") }

  function take(line) {
    var e
    try { e = JSON.parse(line) } catch (error) { return }
    switch (e.event) {
    case "state":
      phase = String(e.state)
      if (phase === "listening" && !holding) open()
      if (phase !== "listening") level = 0
      break
    case "level": level = Number(e.level) || 0; break
    case "you":
      reading = false
      you = String(e.text)
      reply = ""
      step = ""
      notice = ""
      break
    case "paragraph": if (reply !== "") reply += "\n\n"; break
    case "text":
      if (reply.length < 100000) reply += String(e.text)
      if (settings.text !== "unspoken" || e.aloud !== true) reading = true
      streaming = true
      quiet.restart()
      if (!speaking) word()
      break
    case "step":
      step = stepText(String(e.verb), String(e.what))
      streaming = false
      break
    case "ask":
      asks = asks.concat([e])
      tell({ do: "speak", text: strings.t("ask").arg(stepText(String(e.verb), String(e.what))),
             english: english("ask").arg(english(stepKey(String(e.verb))).arg(String(e.what))), lang: Commons.I18n.language })
      open()
      break
    case "unask": asks = asks.filter(function(a) { return a.id !== e.id }); break
    case "done":
      asks = []
      step = ""
      if (e.error) notice = strings.t("error.agent").arg(String(e.error))
      open()
      break
    case "speaking": speaking = true; break
    case "word": word(); break
    case "quiet": speaking = false; break
    case "settings":
      settings = e
      canSpeak = e.installed === true
      muted = e.muted === true
      break
    case "unheard": notice = strings.t("unheard"); break
    case "terminal": notice = strings.t("terminal").arg(String(e.agent)); break
    case "forgotten":
      asks = []
      step = ""
      if (e.idle === true) opened = false
      else { you = ""; reply = "" }
      break
    case "error":
      notice = strings.t("error." + String(e.what)).arg(String(e.detail))
      open()
      break
    }
  }

  readonly property alias strings: strings
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }
  // Removed and added again, or updated, the plugin has new files that the old watchers don't see.
  onWidgetsChanged: if (widgets === 1) {
    strings.directory = ""
    strings.directory = Qt.resolvedUrl("i18n")
  }

  // A modifier is also pressed for shortcuts, which shouldn't flash the bubble.
  Timer { id: heldLong; interval: 250; onTriggered: root.open() }

  Timer { id: quiet; interval: 900; onTriggered: root.streaming = false }

  Timer {
    interval: Math.min(60000, 6000 + 70 * (root.reply.length + root.notice.length))
    running: root.reading && root.phase === "idle" && !root.speaking && !root.hovered
    onTriggered: root.reading = false
  }

  Process {
    id: backend
    property bool ready: false
    command: ["python3", "-B", root.directory + "voice.py"]
    stdinEnabled: true
    stdout: SplitParser { onRead: function(line) { root.take(line) } }
    stderr: SplitParser { onRead: function(line) { console.warn("voice:", line) } }
    onStarted: {
      ready = true
      if (root.locked) root.tell({ do: "lock", locked: true })
      root.tell({ do: "language", lang: Commons.I18n.language })
      var commands = root.waiting
      root.waiting = []
      for (var i = 0; i < commands.length; i++) root.tell(commands[i])
    }
    onExited: function(code) {
      ready = false
      root.speaking = false
      root.asks = []
      root.phase = "idle"
      if (code !== 0) root.notice = strings.t("error.backend")
      if (root.waiting.length > 0) Qt.callLater(function() { backend.running = true })
    }
  }

  FileView {
    id: palette
    path: Commons.Color.currentThemePath + "/colors.toml"
    onLoaded: {
      var found = /^\s*green\s*=\s*["']?(#[0-9a-fA-F]{6})\b/m.exec(text())
      root.listenColor = found ? found[1] : Commons.Color.accent
    }
  }
  Connections {
    target: Commons.Color
    function onAccentChanged() { palette.reload() }
    function onBackgroundChanged() { palette.reload() }
  }

  Connections {
    target: Commons.I18n
    function onLanguageChanged() { if (backend.ready) root.tell({ do: "language", lang: Commons.I18n.language }) }
  }

  Bubble { id: bubble; voice: root }
  readonly property alias bubble: bubble

  IpcHandler {
    target: "omaracle"
    enabled: root.widgets > 0
    function press(): void { root.press() }
    function hold(): void { root.hold() }
    function release(): void { root.release() }
    function toggle(): void { root.toggle() }
    function show(): void { root.opened ? root.close() : root.open() }
    function end(): void { root.end() }
    function cancel(): void { root.tell({ do: "cancel" }) }
    function say(text: string): void { root.say(text) }
    function fresh(): void { root.tell({ do: "new" }) }
    function settings(): void { root.showSettings() }
    function mute(): void { root.tell({ do: "mute" }) }
    function status(): string { return root.phase }
  }
}
