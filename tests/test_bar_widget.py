"""Exercise the bar's JS with in-memory snapshots and a fake Quickshell process."""

import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


PLUGIN = Path(__file__).resolve().parents[1] / "data" / "shell-plugin"
QML = (PLUGIN / "BarWidget.qml").read_text()


class BarWidgetTests(unittest.TestCase):
    def test_catalog_covers_widget(self):
        catalog = json.loads((PLUGIN / "i18n" / "en.json").read_text())
        self.assertEqual(set(catalog), set(re.findall(r'strings\.t\("([^"]+)"\)', QML)))

    def test_tooltip_and_label_use_plain_text(self):
        self.assertIn("tooltipText: root.tip", QML)
        self.assertIn("root.bar.showTooltip(root, root.tip)", QML)
        self.assertIn("readonly property string tip: root.safeText(", QML)
        self.assertIn("textFormat: Text.PlainText", QML)

    def evaluate(self, script):
        if not shutil.which("node"):
            self.skipTest("node is needed to exercise QML JavaScript without a running shell")
        functions = re.findall(r"^  function \w+\([^)]*\) \{(?:[^\n]*\}$|.*?^  \})", QML, re.M | re.S)
        mocks = """
        const assert = require("node:assert/strict")
        const Qt = {ControlModifier: 1}
        const Util = {wheelSteps: (carry, delta) => ({
          steps: Math.trunc((carry + delta) / 120), remainder: (carry + delta) % 120
        })}
        let calls = []
        const control = {running: false, exec(args) { calls.push(args) }}
        const volumeTimer = {
          running: false, start() { this.running = true }, stop() { this.running = false }, restart() { this.start() }
        }
        const root = {
          program: '/usr/bin/omaamp', player: {previous() { calls.push('prev') }, next() { calls.push('next') }},
          speakers: [], volumeTarget: 'speaker', pendingVolume: '', wheelRemainder: 0,
          wheel, queueVolume, flushVolume, cancelVolume, safeText, readJson
        }
        """
        result = subprocess.run(["node", "-"], input="\n".join(functions) + mocks + script,
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_atomic_snapshot_and_literal_id(self):
        self.evaluate(r"""
        const id = "connect:my 'room' $(echo x)"
        const name = '<img src="https://example.invalid">'
        const row = {id, name, active:true, reachable:true, volume:35, amp:false}
        assert(!safeText(name).includes('<'))
        assert.deepEqual(readSpeakers('['), [])
        assert.deepEqual(readSpeakers('{}'), [])
        root.speakers = readSpeakers(JSON.stringify([row, null, {...row, id:'-h'}]))
        assert.equal(root.speakers.length, 1)
        selectSpeaker({...row, reachable:false})
        selectSpeaker(row)
        assert.deepEqual(calls, [['/usr/bin/omaamp','speaker',id]])
        root.player = null
        assert.deepEqual(readSpeakers(JSON.stringify([row])), [])
        selectSpeaker(row)
        assert.equal(calls.length, 1)
        """)

    def test_volume_ownership(self):
        self.evaluate("""
        const row = {id:'a', active:true, reachable:true, volume:0, amp:false}
        assert.equal(volumeTargetFor(row), 'a')
        for (const change of [{amp:true}, {active:false}, {reachable:false}, {volume:null}, {volume:-1}])
          assert.equal(volumeTargetFor({...row, ...change}), '')
        root.player = null
        assert.equal(volumeTargetFor(row), '')
        """)

    def test_wheel_and_slider_coalesce_and_cancel(self):
        self.evaluate("""
        wheel(120, 0)
        wheel(-120, 0)
        wheel(60, Qt.ControlModifier)
        assert.equal(root.pendingVolume, '')
        wheel(60, Qt.ControlModifier)
        wheel(120, Qt.ControlModifier)
        assert.deepEqual(calls, ['prev','next'])
        flushVolume()
        assert.deepEqual(calls.pop(), ['/usr/bin/omaamp','vol','+10','--speaker','speaker'])
        queueVolume(25, false)
        queueVolume(40, false)
        control.running = true
        flushVolume()
        assert.equal(calls.length, 2)
        control.running = false
        flushVolume()
        assert.deepEqual(calls.pop(), ['/usr/bin/omaamp','vol','40','--speaker','speaker'])
        wheel(120, Qt.ControlModifier)
        cancelVolume()
        flushVolume()
        root.volumeTarget = ''
        wheel(-120, Qt.ControlModifier)
        flushVolume()
        assert.deepEqual(calls, ['prev','next'])
        """)


if __name__ == "__main__":
    unittest.main()
