pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Services.Mpris
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Click the note to play/pause, the title to restore, or middle-click for
// next. Scroll to skip, Ctrl+scroll for volume. Right-click for the card.
BarWidget {
  id: root
  moduleName: "christianlanng.omaamp"

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  readonly property var player: {
    const list = Mpris.players ? Mpris.players.values : []
    for (let i = 0; i < list.length; i++) {
      if (list[i] && list[i].dbusName === "org.mpris.MediaPlayer2.omaamp") return list[i]
    }
    return null
  }
  readonly property bool playing: !!(player && player.isPlaying)
  readonly property string title: player ? (player.trackTitle || "").slice(0, 256) : ""
  readonly property string artist: player ? (player.trackArtist || "").slice(0, 256) : ""
  readonly property bool hasTrack: title !== ""
  readonly property string stateDir: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/omaamp/"

  // WatchedFile uses two FileViews to rearm the watch before reading an
  // atomic replacement. Neither persisted file is evidence of a live player.
  Commons.WatchedFile { id: guardFile; path: root.player ? root.stateDir + "callguard.json" : "" }
  Commons.WatchedFile { id: speakerFile; path: root.player ? root.stateDir + "speakers.json" : "" }
  readonly property var guard: player ? (readJson(guardFile.text) || {}) : ({})
  readonly property bool guardOn: guard.enabled === true && guard.action !== "off"
  readonly property bool inCall: guard.in_call === true
  readonly property bool pausedForCall: inCall && guard.paused_for_call === true
  readonly property string callStatus: pausedForCall ? strings.t("calls.paused")
    : guard.lowered === true ? strings.t("calls.lowered") : strings.t("calls.mic")
  readonly property var speakers: readSpeakers(speakerFile.text)
  readonly property var currentSpeaker: speakers.find(s => s.active === true) || null
  readonly property string volumeTarget: volumeTargetFor(currentSpeaker)
  readonly property string program: "/usr/bin/omaamp" // tools/build-npm.sh puts the user's own there
  property int wheelRemainder: 0
  property string pendingVolume: ""
  property string sentVolume: ""
  property bool commandFailed: false
  property bool popupOpen: false
  readonly property int maxLabelWidth: Number(setting("maxWidth", 200))
  readonly property bool labelShown: !root.vertical && (root.hasTrack || root.pausedForCall)
  readonly property string label: root.pausedForCall ? root.callStatus
    : root.title + (root.artist ? " · " + root.artist : "")
  readonly property string tip: root.safeText((root.hasTrack
    ? root.title + (root.artist ? " — " + root.artist : "")
    : root.player ? "Omaamp" : strings.t("player.closed")) + (root.inCall ? "\n" + root.callStatus : ""))

  onVolumeTargetChanged: root.cancelVolume()
  onPlayerChanged: {
    root.cancelVolume()
    root.commandFailed = false
  }

  function close() { popupOpen = false }
  function openPlayer() {
    if (root.bar) root.bar.run("omarchy-launch-or-focus christianlanng.Omaamp 'uwsm-app -- " + root.program + "'")
  }
  function togglePlay() {
    if (root.player && root.player.canTogglePlaying) root.player.togglePlaying()
    else root.openPlayer()
  }
  function press(button, onLabel) {
    if (button === Qt.RightButton) root.popupOpen = !root.popupOpen
    else if (button === Qt.MiddleButton) {
      if (root.player) root.player.next()
    } else if (onLabel) root.openPlayer()
    else root.togglePlay()
  }
  function safeText(value) {
    // Shared controls may use AutoText. Keep markup-shaped names literal.
    return value.replace(/</g, "‹").replace(/>/g, "›")
  }
  function readJson(raw) {
    if (!raw || raw.length > 262144) return null
    try { return JSON.parse(raw) } catch (e) { return null }
  }
  function readSpeakers(raw) {
    if (!root.player) return []
    var rows = root.readJson(raw)
    if (!Array.isArray(rows)) return []
    return rows.filter(s => s && typeof s.id === "string" && s.id.length <= 512
      && /^[^-\s]/.test(s.id) && !/[\x00-\x1f]/.test(s.id)
      && typeof s.name === "string" && s.name.length > 0 && s.name.length <= 512).slice(0, 128)
  }
  function volumeTargetFor(speaker) {
    return root.player && speaker && speaker.active === true && speaker.reachable === true
      && speaker.amp === false && Number.isInteger(speaker.volume) && speaker.volume >= 0 && speaker.volume <= 100
      ? speaker.id : ""
  }
  function selectSpeaker(speaker) {
    if (!root.player || control.running || speaker.reachable !== true) return
    root.cancelVolume()
    root.commandFailed = false
    control.exec([root.program, "speaker", speaker.id])
  }
  function wheel(delta, modifiers) {
    if (!root.player || !delta) return
    if (modifiers & Qt.ControlModifier) {
      const step = Util.wheelSteps(root.wheelRemainder, delta)
      root.wheelRemainder = step.remainder
      if (step.steps) root.queueVolume(step.steps * 5, true)
    } else if (delta > 0) root.player.previous()
    else root.player.next()
  }
  function cancelVolume() {
    volumeTimer.stop()
    root.wheelRemainder = 0
    root.pendingVolume = ""
    root.sentVolume = ""
  }
  function queueVolume(value, relative) {
    if (!root.volumeTarget || (control.running && control.command[1] === "speaker")) return
    // Keep wheel steps relative to the live level. A slider release supersedes
    // all earlier input, and further steps then adjust that absolute target.
    var pending = root.pendingVolume
    if (relative) value += Number(pending)
    if (relative && (!pending || /^[+-]/.test(pending))) {
      value = Math.max(-100, Math.min(100, value))
      root.pendingVolume = value ? (value > 0 ? "+" : "") + value : ""
    } else {
      root.pendingVolume = String(Math.max(0, Math.min(100, Math.round(value))))
    }
    if (!volumeTimer.running) volumeTimer.start()
  }
  function flushVolume() {
    if (!root.volumeTarget || !root.pendingVolume) return
    if (control.running) {
      volumeTimer.restart()
      return
    }
    root.commandFailed = false
    root.sentVolume = root.pendingVolume
    root.pendingVolume = ""
    control.exec([root.program, "vol", root.sentVolume, "--speaker", root.volumeTarget])
  }

  Timer { id: volumeTimer; interval: 250; onTriggered: root.flushVolume() }
  Process {
    id: control
    onExited: function(code) {
      root.sentVolume = ""
      root.commandFailed = !!root.player && code !== 0
    }
  }
  Process {
    id: toggleGuard
    command: [root.program, "callguard", "--toggle"]
    onExited: function(code) { root.commandFailed = !!root.player && code !== 0 }
  }

  implicitWidth: icon.implicitWidth + (labelShown ? labelBox.width + Style.spacing.controlPaddingX : 0)
  implicitHeight: barSize

  Behavior on implicitWidth {
    NumberAnimation { duration: Style.duration(180); easing.type: Easing.OutCubic }
  }

  BarIconButton {
    id: icon
    anchors.left: parent.left
    anchors.verticalCenter: parent.verticalCenter
    bar: root.bar
    text: root.pausedForCall ? "󰏤" : "󰝚"
    active: root.playing || root.pausedForCall
    activeColor: Commons.Color.accent
    dimmed: !root.player
    tooltipText: root.tip
    onPressed: function(button) { root.press(button, false) }
  }

  Item {
    id: labelBox
    anchors.left: icon.right
    anchors.verticalCenter: parent.verticalCenter
    width: Math.min(root.maxLabelWidth, labelText.implicitWidth)
    height: root.barSize
    visible: root.labelShown
    clip: true

    Text {
      id: labelText
      textFormat: Text.PlainText
      anchors.verticalCenter: parent.verticalCenter
      anchors.left: parent.left
      width: parent.width
      text: root.label
      color: root.pausedForCall ? Commons.Color.accent : (root.bar ? root.bar.barForeground : Commons.Color.foreground)
      opacity: root.playing || root.pausedForCall ? 0.9 : 0.55
      font.family: root.bar ? root.bar.fontFamily : Style.font.family
      font.pixelSize: Style.font.body
      elide: Text.ElideRight
    }

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      acceptedButtons: Qt.LeftButton | Qt.RightButton | Qt.MiddleButton
      onClicked: function(mouse) { root.press(mouse.button, true) }
      onEntered: if (root.bar) root.bar.showTooltip(root, root.tip)
      onExited: if (root.bar) root.bar.hideTooltip(root)
    }
  }

  // BarIconButton's wheelMoved drops the modifiers. Cover both hit targets
  // with a wheel-only area, leaving clicks and hover to the controls beneath.
  MouseArea {
    anchors.fill: parent
    acceptedButtons: Qt.NoButton
    onWheel: function(event) {
      root.wheel(event.angleDelta.y, event.modifiers)
      event.accepted = true
    }
  }

  component CardText: Text {
    textFormat: Text.PlainText
    color: Commons.Color.popups.text
    font.family: Style.font.family
    font.pixelSize: Style.font.bodySmall
    elide: Text.ElideRight
  }

  component CardButton: Button {
    foreground: Commons.Color.popups.text
    opacity: enabled ? 1 : 0.45
  }

  PopupCard {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    contentWidth: popup.fittedContentWidth(Style.space(330))
    contentHeight: popup.fittedContentHeight(column.implicitHeight)

    Flickable {
      anchors.fill: parent
      clip: true
      contentWidth: width
      contentHeight: column.implicitHeight
      boundsBehavior: Flickable.StopAtBounds

      Column {
        id: column
        width: parent.width
        spacing: Style.space(8)

        Row {
          spacing: Style.space(10)
          width: parent.width

          BorderSurface {
            width: Style.space(64)
            height: width
            radius: Style.spacing.labelGap
            color: Style.normalFillFor(Commons.Color.popups.text, Commons.Color.accent)
            borderSpec: Border.controlSpec("normal", Commons.Color.popups.text, Commons.Color.accent)

            Image {
              id: artwork
              anchors.fill: parent
              anchors.margins: Style.space(2)
              fillMode: Image.PreserveAspectCrop
              asynchronous: true
              source: root.player && /^https:\/\//.test(root.player.trackArtUrl) ? root.player.trackArtUrl : ""
              visible: status === Image.Ready
            }

            CardText {
              anchors.centerIn: parent
              visible: !artwork.visible
              text: "󰝚"
              font.pixelSize: Style.font.displayLarge
            }
          }

          Column {
            spacing: Style.space(4)
            width: parent.width - Style.space(74)

            CardText {
              width: parent.width
              text: root.hasTrack ? root.title : root.player ? strings.t("player.empty") : strings.t("player.closed")
              font.pixelSize: Style.font.subtitle
              font.bold: true
            }

            CardText {
              text: root.artist
              opacity: 0.8
              width: parent.width
              visible: text !== ""
            }

            CardText {
              text: root.player ? (root.player.trackAlbum || "").slice(0, 256) : ""
              opacity: 0.65
              font.pixelSize: Style.font.caption
              width: parent.width
              visible: text !== ""
            }
          }
        }

        Row {
          visible: !!root.player
          anchors.horizontalCenter: parent.horizontalCenter
          spacing: Style.space(6)

          CardButton {
            iconText: "󰒮"
            enabled: !!(root.player && root.player.canGoPrevious)
            onClicked: root.player.previous()
          }

          CardButton {
            iconText: root.playing ? "󰏤" : "󰐊"
            horizontalPadding: Style.spacing.panelGap
            iconSize: Style.font.iconLarge
            onClicked: root.togglePlay()
          }

          CardButton {
            iconText: "󰒭"
            enabled: !!(root.player && root.player.canGoNext)
            onClicked: root.player.next()
          }
        }

        PanelSeparator { foreground: Commons.Color.popups.text }

        Column {
          width: parent.width
          visible: !!root.player
          spacing: Style.space(4)

          PanelSectionHeader {
            foreground: Commons.Color.popups.text
            width: parent.width
            elide: Text.ElideRight
            text: !root.speakers.length ? strings.t("speakers.empty")
              : root.currentSpeaker ? strings.t("speakers.current").arg(root.safeText(root.currentSpeaker.name))
              : strings.t("speakers.title")
          }

          ListView {
            id: speakerList
            visible: count > 0
            width: parent.width
            height: Math.min(count, 5) * Style.spacing.controlHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            model: root.speakers
            delegate: CardButton {
              required property var modelData
              width: speakerList.width
              height: Style.spacing.controlHeight
              leftAlign: true
              selected: modelData.active === true
              enabled: modelData.reachable === true && !control.running
              iconText: selected ? "✓" : "󰓃"
              text: root.safeText(modelData.reachable ? modelData.name : strings.t("speakers.offline").arg(modelData.name))
              onClicked: root.selectSpeaker(modelData)
            }
          }

          Row {
            visible: !!root.volumeTarget
            width: parent.width
            spacing: Style.space(8)

            PanelSlider {
              id: slider
              bar: root.bar
              property string dragTarget: ""
              readonly property string requested: root.pendingVolume || root.sentVolume
              width: parent.width - percent.width - parent.spacing
              maximum: 100
              step: 5
              integer: true
              enabled: !(control.running && control.command[1] === "speaker")
              value: !root.volumeTarget ? 0 : /^\d+$/.test(requested)
                ? Number(requested) : root.currentSpeaker.volume
              onDraggingChanged: if (dragging) dragTarget = root.volumeTarget
              onReleased: function(level) {
                if (!dragTarget || dragTarget === root.volumeTarget) root.queueVolume(level, false)
                dragTarget = ""
              }
            }

            CardText {
              id: percent
              width: Style.space(44)
              anchors.verticalCenter: parent.verticalCenter
              horizontalAlignment: Text.AlignRight
              text: strings.t("volume.percent").arg(Commons.I18n.formatNumber(slider.liveValue))
            }
          }

          CardText {
            visible: !!root.currentSpeaker && !root.volumeTarget
            width: parent.width
            text: root.currentSpeaker && root.currentSpeaker.amp ? strings.t("volume.amp") : strings.t("volume.unknown")
          }
        }

        CardText {
          visible: root.commandFailed
          width: parent.width
          text: strings.t("control.failed")
          color: Commons.Color.urgent
        }

        CardText {
          width: parent.width
          wrapMode: Text.Wrap
          visible: root.inCall
          text: (root.guard.app ? strings.t("calls.app").arg(root.callStatus).arg(String(root.guard.app).slice(0, 64)) : root.callStatus)
            + (root.pausedForCall && root.guard.autoresume === true ? "\n" + strings.t("calls.resume") : "")
          color: Commons.Color.accent
        }

        Row {
          width: parent.width
          spacing: Style.space(6)

          CardButton {
            width: guardButton.visible ? (parent.width - parent.spacing) / 2 : parent.width
            text: root.player ? strings.t("player.open") : strings.t("player.start")
            iconText: "󰝚"
            onClicked: { root.close(); root.openPlayer() }
          }

          CardButton {
            id: guardButton
            width: (parent.width - parent.spacing) / 2
            visible: typeof root.guard.enabled === "boolean"
            enabled: !toggleGuard.running
            text: !root.guardOn ? strings.t("calls.off") : root.guard.action === "lower" ? strings.t("calls.lower") : strings.t("calls.pause")
            selected: root.guardOn
            onClicked: toggleGuard.running = true
          }
        }
      }
    }
  }
}
