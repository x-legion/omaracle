import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Chord.js" as Chord

Column {
  id: root

  required property var voice
  readonly property var strings: voice.strings
  readonly property var now: voice.settings

  function set(key, value) {
    voice.tell({ do: "set", key: key, value: value, sample: strings.t("sample"), english: voice.english("sample"), lang: Commons.I18n.language })
  }
  function home(path) {
    var base = Quickshell.env("HOME")
    return path === base ? "~" : path.indexOf(base + "/") === 0 ? "~" + path.slice(base.length) : path
  }
  // Omarchy's default, or one of those installed, which show once "custom" is chosen.
  function sources(key) {
    var chosen = now[key] || "", standard = now.defaults ? now.defaults[key] : ""
    var found = now.choices ? now.choices[key] : []
    if (chosen !== "" && found.indexOf(chosen) < 0) found = found.concat([chosen])
    var options = [{ value: "default", label: standard ? strings.t("source.named").arg(standard) : strings.t("source.default") }]
    if (found.length > 0) options.push({ value: "custom", label: strings.t("source.custom") })
    return chosen === "" ? options : options.concat(found.map(function(name) { return { value: name, label: name } }))
  }
  function pickSource(key, value) {
    if (value === "custom") {
      if (now[key]) return
      var found = now.choices[key]
      value = found.indexOf(now.defaults[key]) >= 0 ? now.defaults[key] : found[0]
    }
    set(key, value === "default" ? "" : value)
  }
  // The voice install that the plugin folder offers, when nothing is installed.
  property bool installRunning: false
  property bool installFailed: false
  property var installLog: []
  function startInstall() {
    if (root.installRunning) return
    root.installRunning = true
    root.installFailed = false
    root.installLog = []
    installVoice.running = true
  }
  function takeInstall(text) {
    var lines = String(text).split("\n")
    for (var i = 0; i < lines.length; i++) {
      if (lines[i] !== "") root.installLog = root.installLog.concat([lines[i]])
    }
    if (root.installLog.length > 200) root.installLog = root.installLog.slice(root.installLog.length - 200)
  }
  // Compact voice browser: gender/character filter + one scrollable name list.
  property string voiceFilter: "female"
  function currentVoiceEntry() {
    var voices = root.now.voices || []
    for (var i = 0; i < voices.length; i++) {
      if (voices[i].name === root.now.voice) return voices[i]
    }
    return null
  }
  function syncVoiceFilter() {
    var entry = root.currentVoiceEntry()
    if (entry) {
      if (entry.locale === "characters") root.voiceFilter = "characters"
      else if (entry.gender === "male") root.voiceFilter = "male"
      else if (entry.gender === "female") root.voiceFilter = "female"
    }
  }
  onNowChanged: root.syncVoiceFilter()
  Component.onCompleted: root.syncVoiceFilter()
  function filteredVoiceOptions() {
    var voices = root.now.voices || []
    var options = []
    for (var i = 0; i < voices.length; i++) {
      var entry = voices[i]
      if (root.voiceFilter === "characters") {
        if (entry.locale === "characters") options.push(entry)
      } else if (entry.gender === root.voiceFilter) {
        options.push(entry)
      }
    }
    return options
  }

  // The user's bindings.lua holds the shortcut, so it is read again each time.
  property var keys: ""
  property string problem: ""
  function shortcuts(args) {
    if (shortcut.running) return
    shortcut.command = ["python3", "-B", voice.directory + "shortcuts.py"].concat(args)
    shortcut.running = true
  }
  function record() {
    problem = ""
    recorder.first = ""
    voice.recording = !voice.recording
    if (voice.recording) recorder.forceActiveFocus()
  }
  // "Never" lets every agent do everything from then on, so it is asked for once more.
  property bool confirming: false
  function pickPermissions(value) {
    confirming = value === "never" && now.permissions !== "never"
    if (!confirming) set("permissions", value)
  }
  function allowEverything() {
    confirming = false
    voice.tell({ do: "set", key: "permissions", value: "never", confirmed: true })
  }
  onVisibleChanged: {
    confirming = false
    voice.recording = false
    problem = ""
    if (visible) shortcuts(["show"])
  }

  spacing: Style.space(8)

  Choices {
    width: parent.width
    label: root.strings.t("set.keys")
    options: [{ value: "record", label: root.voice.recording ? root.strings.t("keys.recording")
                : root.keys === null ? root.strings.t("keys.byhand") : root.keys || root.strings.t("keys.none") }]
      .concat(root.keys && !root.voice.recording ? [{ value: "off", label: root.strings.t("keys.off") }] : [])
    value: root.voice.recording ? "record" : ""
    onPicked: function(value) {
      if (root.keys === null) return
      if (value === "record") root.record()
      else { root.problem = ""; root.shortcuts(["off"]) }
    }
  }
  Text {
    width: parent.width
    visible: root.problem !== ""
    textFormat: Text.PlainText
    wrapMode: Text.Wrap
    maximumLineCount: 4
    elide: Text.ElideRight
    color: Commons.Color.warning
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    text: root.problem
  }

  Repeater {
    model: ["agent", "dictation"]
    Choices {
      required property string modelData
      width: root.width
      label: root.strings.t("set." + modelData)
      options: root.sources(modelData)
      values: root.now[modelData] ? ["custom", root.now[modelData]] : ["default"]
      onPicked: function(value) { root.pickSource(modelData, value) }
    }
  }
  Choices {
    width: parent.width
    visible: root.voice.canSpeak
    label: root.strings.t("set.aloud")
    options: ["always", "spoken", "never"].map(function(v) { return { value: v, label: root.strings.t("aloud." + v) } })
    value: root.voice.muted ? "never" : String(root.now.aloud)
    onPicked: function(value) { root.set("aloud", value) }
  }
  Choices {
    width: parent.width
    visible: root.voice.canSpeak
    label: root.strings.t("set.text")
    options: ["always", "unspoken"].map(function(v) { return { value: v, label: root.strings.t("text." + v) } })
    value: String(root.now.text)
    onPicked: function(value) { root.set("text", value) }
  }
  Column {
    width: parent.width
    visible: root.voice.canSpeak
    spacing: Style.space(6)

    Text {
      width: parent.width
      textFormat: Text.PlainText
      text: root.strings.t("set.voice")
      color: Commons.Color.muted
      font.family: Style.font.family
      font.pixelSize: Style.font.body
    }

    Choices {
      width: parent.width
      label: ""
      options: [
        { value: "female", label: root.strings.t("voice.female") },
        { value: "male", label: root.strings.t("voice.male") },
        { value: "characters", label: root.strings.t("voice.characters") }
      ]
      value: root.voiceFilter
      onPicked: function(value) { root.voiceFilter = value }
    }

    Flickable {
      id: voiceList
      width: parent.width
      height: Math.min(Style.space(150), voiceListColumn.implicitHeight)
      clip: true
      contentHeight: voiceListColumn.implicitHeight
      boundsBehavior: Flickable.StopAtBounds
      flickableDirection: Flickable.VerticalFlick

      Column {
        id: voiceListColumn
        width: voiceList.width
        spacing: Style.space(3)

        Repeater {
          model: root.filteredVoiceOptions()
          Button {
            required property var modelData
            width: voiceList.width
            horizontalPadding: Style.space(8)
            text: modelData.name
            bordered: true
            selected: String(root.now.voice) === String(modelData.name)
            onClicked: root.set("voice", String(modelData.name))
          }
        }

        Text {
          width: voiceList.width
          visible: root.filteredVoiceOptions().length === 0
          textFormat: Text.PlainText
          wrapMode: Text.Wrap
          color: Commons.Color.muted
          font.family: Style.font.family
          font.pixelSize: Style.font.body
          text: root.strings.t("voice.none")
        }
      }
    }
  }
  Choices {
    width: parent.width
    label: root.strings.t("set.answer")
    options: [
      { value: "hold", label: root.strings.t("answer.hold") },
      { value: "handsfree", label: root.strings.t("answer.handsfree") }
    ]
    value: String(root.now.answerMode || "hold")
    onPicked: function(value) { root.set("answerMode", value) }
  }
  Choices {
    width: parent.width
    label: root.strings.t("set.live")
    options: [
      { value: "false", label: root.strings.t("live.off") },
      { value: "true", label: root.strings.t("live.on") }
    ]
    value: String(root.now.liveListen === true)
    onPicked: function(value) { root.set("liveListen", value === "true") }
  }
  Choices {
    width: parent.width
    label: root.strings.t("set.autolistening")
    options: [
      { value: "true", label: root.strings.t("autolistening.on") },
      { value: "false", label: root.strings.t("autolistening.off") }
    ]
    value: String(root.now.autoListen === true)
    onPicked: function(value) { root.set("autoListen", value === "true") }
  }
  Choices {
    width: parent.width
    visible: root.voice.canSpeak
    label: root.strings.t("set.speed")
    options: [0.8, 1, 1.25, 1.5].map(function(v) { return { value: v, label: Commons.I18n.formatNumber(v, v === 1 ? 0 : v === 1.25 ? 2 : 1) + "×" } })
    value: String(root.now.speed)
    onPicked: function(value) { root.set("speed", Number(value)) }
  }
  Text {
    width: parent.width
    visible: !root.voice.canSpeak
    textFormat: Text.PlainText
    wrapMode: Text.Wrap
    color: Commons.Color.muted
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    text: root.strings.t(root.now.speechless === true ? "error.speech" : "nospeech").replace("%1", "")
  }
  Button {
    width: parent.width
    visible: !root.voice.canSpeak
    enabled: !root.installRunning
    text: root.installRunning ? root.strings.t("installing") : root.strings.t("installvoice")
    onClicked: root.startInstall()
  }
  Text {
    width: parent.width
    visible: !root.voice.canSpeak && root.installLog.length > 0
    textFormat: Text.PlainText
    wrapMode: Text.Wrap
    maximumLineCount: 6
    elide: Text.ElideRight
    color: Commons.Color.muted
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    text: root.installLog.slice(Math.max(0, root.installLog.length - 6)).join("\n")
  }
  Text {
    width: parent.width
    visible: !root.voice.canSpeak && root.installFailed
    textFormat: Text.PlainText
    wrapMode: Text.Wrap
    color: Commons.Color.muted
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    text: root.strings.t("installfailed")
  }
  Process {
    id: installVoice
    command: ["bash", root.voice.directory + "setup-speech.sh"]
    stdout: StdioCollector {
      onStreamFinished: root.takeInstall(text)
    }
    stderr: StdioCollector {
      onStreamFinished: root.takeInstall(text)
    }
    onExited: function(code) {
      root.installRunning = false
      root.installFailed = code !== 0
      if (code === 0) voice.tell({ do: "settings" })
    }
  }
  Choices {
    width: parent.width
    label: root.strings.t("set.size")
    options: Array.from({ length: root.voice.bubble.orbSizes }, function(_, i) { return { value: i, label: Commons.I18n.formatNumber(i + 1) } })
    value: String(root.voice.bubble.orbSize)
    onPicked: function(value) { root.voice.bubble.resize(Number(value)) }
  }
  Choices {
    width: parent.width
    label: root.strings.t("set.hide")
    options: [
      { value: 0, label: root.strings.t("permissions.never") },
      { value: 5, label: root.strings.t("hide.seconds").arg(Commons.I18n.formatNumber(5)) },
      { value: 10, label: root.strings.t("hide.seconds").arg(Commons.I18n.formatNumber(10)) }
    ]
    value: [0, 5, 10].indexOf(Number(root.now.hideDelay || 0)) >= 0 ? String(Number(root.now.hideDelay || 0)) : ""
    onPicked: function(value) { root.set("hideDelay", Number(value)) }
  }
  Row {
    width: parent.width
    visible: [0, 5, 10].indexOf(Number(root.now.hideDelay || 0)) < 0
    spacing: Style.space(8)
    Text { text: root.strings.t("source.custom"); color: Commons.Color.muted; font.family: Style.font.family; font.pixelSize: Style.font.body }
    TextInput {
      width: Style.space(72)
      text: String(root.now.hideDelay || 0)
      validator: IntValidator { bottom: 1; top: 3600 }
      onAccepted: root.set("hideDelay", Math.max(1, Math.min(3600, Number(text))))
    }
  }
  Choices {
    width: parent.width
    label: root.strings.t("set.permissions")
    options: ["never", "auto", "manual"].map(function(v) { return { value: v, label: root.strings.t("permissions." + v) } })
    value: String(root.now.permissions)
    onPicked: function(value) { root.pickPermissions(value) }
  }
  Text {
    width: parent.width
    visible: root.confirming
    textFormat: Text.PlainText
    wrapMode: Text.Wrap
    color: Commons.Color.warning
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    text: root.strings.t("permissions.confirm")
  }
  Flow {
    width: parent.width
    visible: root.confirming
    spacing: Style.space(8)
    Button {
      bordered: true
      text: root.strings.t("cancel")
      onClicked: root.confirming = false
    }
    Button {
      bordered: true
      text: root.strings.t("permissions.confirm.yes")
      onClicked: root.allowEverything()
    }
  }
  Text {
    width: parent.width
    visible: !root.confirming && (root.now.permissions === "never" || (root.now.permissions === "manual" ? root.now.asks === false : root.now.acts === true))
    textFormat: Text.PlainText
    wrapMode: Text.Wrap
    color: Commons.Color.muted
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    text: root.strings.t(root.now.permissions === "never" ? "permissions.all" : root.now.permissions === "manual" ? "permissions.own" : "permissions.acts").replace("%1", String(root.now.using))
  }
  Choices {
    width: parent.width
    label: root.strings.t("set.folder")
    options: [{ value: "", label: root.home(String(root.now.folder)) }]
    value: "-"
    onPicked: if (!picker.running) picker.running = true
  }

  Process {
    id: picker
    command: ["omarchy-file-select", "--directory", "--title", root.strings.t("set.folder")]
    stdout: StdioCollector {
      onStreamFinished: {
        var path = text.replace(/\n$/, "")
        if (path !== "") root.set("folder", path)
      }
    }
  }

  Item {
    id: recorder
    width: 0
    height: 0
    property string first: ""

    Keys.onPressed: function(event) {
      if (!root.voice.recording) return
      event.accepted = true
      if (event.isAutoRepeat) return
      var modifier = Chord.modifier(event.key, event.nativeScanCode)
      if (modifier !== "") first = first === "" ? modifier : "more"
      else if (event.key === Qt.Key_Escape && event.modifiers === Qt.NoModifier) root.voice.recording = false
      else finish(Chord.chord(event.key, event.modifiers, event.nativeScanCode, event.text))
    }
    Keys.onReleased: function(event) {
      if (!root.voice.recording || event.isAutoRepeat) return
      event.accepted = true
      if (first !== "" && first === Chord.modifier(event.key, event.nativeScanCode)) finish(Chord.lone(first))
      else first = ""
    }

    function finish(chord) {
      root.voice.recording = false
      if (chord.error) root.problem = root.strings.t("keys.error." + chord.error)
      else root.shortcuts(["set", chord.keys])
    }
  }

  // Keys that already do something have to arrive here instead of doing it.
  ShortcutInhibitor {
    window: root.QsWindow.window
    enabled: root.voice.recording
  }
  Timer {
    interval: 10000
    running: root.voice.recording
    onTriggered: root.voice.recording = false
  }

  Process {
    id: shortcut
    stdout: StdioCollector {
      onStreamFinished: {
        var result
        try { result = JSON.parse(text) } catch (error) { result = { error: "failed", detail: "" } }
        if (result.keys !== undefined) root.keys = result.keys
        if (result.error) root.problem = root.strings.t("keys.error." + result.error).replace("%1", function() { return String(result.detail || "") })
      }
    }
  }
}
