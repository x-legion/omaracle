import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Place.js" as Place

OverlayWindow {
  id: root

  required property var voice

  property string edge: Place.EDGES[0]
  property real along: Place.START
  property int orbSize: Place.SIZE
  readonly property int orbSizes: Place.SIZES.length
  property bool resizing: false
  property bool dragging: false
  property bool overBin: false
  property bool near: false
  onDraggingChanged: voice.dragging = dragging
  onResizingChanged: voice.resizing = resizing
  readonly property alias orbArea: touch
  readonly property alias orbItem: orb
  readonly property bool setting: voice.setting && voice.ask === null
  readonly property bool cardShown: !dragging && (voice.ask !== null || voice.reading || voice.setting || near)
  readonly property var room: Place.room(width, height, orb.width, Style.bar.sizeHorizontal)

  shown: voice.opened
  // The agent and the user work in the windows below.
  shownKeyboardFocus: voice.recording ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None
  WlrLayershell.namespace: "omaracle"
  mask: Region {
    item: root.dragging ? everything : orb
    Region { item: root.cardShown ? card : null }
  }

  function settle() {
    var spot = Place.spot(room, edge, along)
    orb.x = spot.x
    orb.y = spot.y
  }

  function resize(size) {
    size = Place.within(size, 0, orbSizes - 1)
    if (dragging || size === orbSize) return
    resizing = true
    orbSize = size
    settle()
    resizing = false
    save()
  }

  function save() { place.setText(JSON.stringify({ edge: edge, along: along, size: orbSize }) + "\n") }

  function drop() {
    var closes = overBin
    dragging = false
    overBin = false
    if (closes) voice.end()
    else {
      edge = Place.nearest(room, orb.x, orb.y)
      along = Place.along(room, edge, orb.x, orb.y)
      save()
    }
    settle()
  }

  onRoomChanged: if (!dragging) settle()

  // Only written: the shell would read a file of any size.
  FileView {
    id: place
    path: (Quickshell.env("XDG_STATE_HOME") || Quickshell.env("HOME") + "/.local/state") + "/omaracle-place.json"
    preload: false
    printErrors: false
  }
  Process {
    running: true
    command: ["head", "-c", "1000", place.path]
    stderr: StdioCollector {}
    stdout: StdioCollector {
      onStreamFinished: {
        var saved = Place.parse(text)
        root.edge = saved.edge
        root.along = saved.along
        root.orbSize = saved.size
        root.settle()
      }
    }
  }

  // Long enough to cross from the bubble to its card.
  Timer {
    interval: root.near ? 400 : 500
    running: root.near !== (touch.containsMouse || cardHover.hovered) && !root.dragging
    onTriggered: root.near = !root.near
  }
  onNearChanged: voice.hovered = near

  Item { id: everything; anchors.fill: parent }

  PixelBin {
    id: bin
    over: root.overBin
    x: (parent.width - width) / 2
    // Clear of an orb docked below it.
    y: root.room.bottom - height - Style.space(24)
    opacity: root.dragging ? 1 : 0
    visible: opacity > 0
    Behavior on opacity { NumberAnimation { duration: Style.duration(150); easing.type: Easing.OutCubic } }
  }

  Orb {
    id: orb
    cols: Place.SIZES[root.orbSize]
    dot: 2
    rest: 0.6
    framed: true
    mode: root.voice.orbMode
    level: root.voice.level
    listenColor: root.voice.listenColor

    Behavior on x { enabled: !root.dragging && !root.resizing && root.contentRevealed; NumberAnimation { duration: Style.duration(250); easing.type: Easing.OutCubic } }
    Behavior on y { enabled: !root.dragging && !root.resizing && root.contentRevealed; NumberAnimation { duration: Style.duration(250); easing.type: Easing.OutCubic } }

    Connections {
      target: root.voice
      function onWord() { orb.beat() }
    }

    MouseArea {
      id: touch
      anchors.fill: parent
      hoverEnabled: true
      acceptedButtons: Qt.LeftButton | Qt.RightButton
      cursorShape: root.dragging ? Qt.ClosedHandCursor : Qt.PointingHandCursor
      property point grabbed: Qt.point(0, 0)
      property real scrolled: 0

      onPressed: function(mouse) { grabbed = Qt.point(mouse.x, mouse.y) }
      onPositionChanged: function(mouse) {
        if (!(pressedButtons & Qt.LeftButton)) return
        var dx = mouse.x - grabbed.x, dy = mouse.y - grabbed.y
        if (!root.dragging && Math.hypot(dx, dy) < 6) return
        root.dragging = true
        orb.x = Place.within(orb.x + dx, root.room.left, root.room.right)
        orb.y = Place.within(orb.y + dy, root.room.top, root.room.bottom)
        root.overBin = Place.reaches(orb, bin)
      }
      onReleased: function(mouse) {
        if (root.dragging) root.drop()
        else if (mouse.button === Qt.RightButton) root.voice.tell({ do: "cancel" })
        else root.voice.talk()
      }
      // A trackpad sends many small steps for one notch of a wheel.
      onWheel: function(wheel) {
        var turn = wheel.angleDelta.y
        scrolled = scrolled * turn < 0 ? turn : scrolled + turn
        if (Math.abs(scrolled) < 120) return
        root.resize(root.orbSize + (scrolled > 0 ? 1 : -1))
        scrolled = 0
      }
      onExited: scrolled = 0
      onCanceled: if (root.dragging) { root.overBin = false; root.drop() }
    }
  }

  component Label: Text {
    textFormat: Text.PlainText
    color: Commons.Color.popups.text
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    wrapMode: Text.Wrap
  }

  BorderSurface {
    id: card
    width: Style.space(root.setting ? 476 : 320)
    height: column.implicitHeight + contentTopInset + contentBottomInset
    x: root.edge === "right" ? orb.x - width - Style.space(4) : root.edge === "left" ? orb.x + orb.width + Style.space(4)
      : Place.within(orb.x + (orb.width - width) / 2, Style.gapsOut, root.width - width - Style.gapsOut)
    // On a small screen it rather covers the orb than leaves the screen.
    y: Place.within(root.edge === "bottom" ? orb.y - height - Style.space(4) : root.edge === "top" ? orb.y + orb.height + Style.space(4)
      : orb.y + (orb.height - height) / 2, root.room.top + Style.gapsOut, root.height - height - Style.gapsOut)
    radius: Style.cornerRadius
    padding: Style.spacing.popupPadding
    color: Commons.Color.popups.background
    borderSpec: Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Math.max(1, Style.space(2)))
    opacity: root.cardShown ? 1 : 0
    visible: opacity > 0
    Behavior on opacity { NumberAnimation { duration: Style.duration(root.cardShown ? 180 : 120); easing.type: Easing.OutCubic } }

    HoverHandler { id: cardHover; enabled: root.cardShown }

    Column {
      id: column
      x: card.contentLeftInset
      y: card.contentTopInset
      width: card.width - card.contentLeftInset - card.contentRightInset
      spacing: Style.space(8)

      Label {
        width: parent.width
        visible: !root.setting && (root.near || root.voice.ask !== null)
        elide: Text.ElideRight
        wrapMode: Text.NoWrap
        color: Commons.Color.muted
        text: root.voice.phase === "working" && root.voice.step !== "" ? root.voice.step : root.voice.strings.t("phase." + root.voice.phase)
      }

      Label {
        width: parent.width
        visible: !root.setting && root.near && root.voice.you !== ""
        maximumLineCount: 3
        elide: Text.ElideRight
        color: Commons.Color.muted
        text: "“" + root.voice.you + "”"
      }

      Flickable {
        width: parent.width
        height: Math.min(answer.implicitHeight, Style.space(260))
        visible: !root.setting && root.voice.reply !== ""
        clip: true
        contentHeight: answer.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        onContentHeightChanged: if (root.voice.phase !== "idle") contentY = Math.max(0, contentHeight - height)

        Label { id: answer; width: parent.width; text: root.voice.reply }
      }

      Label {
        width: parent.width
        visible: root.voice.notice !== ""
        maximumLineCount: 6
        elide: Text.ElideRight
        color: Commons.Color.warning
        text: root.voice.notice
      }

      Label {
        width: parent.width
        visible: root.voice.ask !== null
        font.bold: true
        text: root.voice.ask ? root.voice.strings.t("ask").arg(root.voice.stepText(root.voice.ask.verb, root.voice.ask.what)) : ""
      }

      Flickable {
        width: parent.width
        height: Math.min(detail.implicitHeight, Style.space(120))
        visible: root.voice.ask !== null
        clip: true
        contentHeight: detail.implicitHeight
        boundsBehavior: Flickable.StopAtBounds

        Label {
          id: detail
          width: parent.width
          wrapMode: Text.WrapAnywhere
          color: Commons.Color.muted
          text: root.voice.ask ? String(root.voice.ask.detail || "") : ""
        }
      }

      SettingsView {
        width: parent.width
        visible: root.setting
        voice: root.voice
      }

      Flow {
        width: parent.width
        visible: root.near || root.voice.ask !== null || root.setting
        spacing: Style.space(8)

        Button {
          visible: root.voice.ask !== null
          bordered: true
          text: root.voice.strings.t("allow")
          onClicked: root.voice.tell({ do: "answer", id: root.voice.ask.id, allow: true })
        }
        Button {
          visible: root.voice.ask !== null
          bordered: true
          text: root.voice.strings.t("deny")
          onClicked: root.voice.tell({ do: "answer", id: root.voice.ask.id, allow: false })
        }
        Button {
          visible: !root.setting && (root.voice.phase !== "idle" || root.voice.speaking) && root.voice.ask === null
          text: root.voice.strings.t(root.voice.phase === "working" || root.voice.phase === "idle" ? "stop" : "cancel")
          onClicked: root.voice.tell({ do: "cancel" })
        }
        Button {
          visible: !root.setting && root.voice.phase === "idle" && root.voice.you !== ""
          text: root.voice.strings.t("new")
          onClicked: root.voice.tell({ do: "new" })
        }
        Button {
          visible: !root.setting && root.voice.canSpeak
          text: root.voice.strings.t(root.voice.muted ? "unmute" : "mute")
          onClicked: root.voice.tell({ do: "mute" })
        }
        Button {
          visible: root.voice.ask === null
          text: root.voice.strings.t(root.setting ? "done" : "settings")
          onClicked: root.setting ? root.voice.setting = false : root.voice.showSettings()
        }
      }
    }
  }
}
