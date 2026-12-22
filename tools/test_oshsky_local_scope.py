"""Run the passive inventory with mock Windows cmdlets, no host inspection."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from _runtime import PWSH


class LocalScope(unittest.TestCase):
    def simulate(self, tail):
        exe = shutil.which(PWSH) or shutil.which('powershell.exe')
        self.assertIsNotNone(exe)
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / 'Get-OshskyLocalScope.ps1'
            shutil.copyfile(Path(__file__).with_name(script.name), script)
            fixture = script.with_name('test.ps1')
            fixture.write_text("""
$ErrorActionPreference = 'Stop'
function Get-NetConnectionProfile { [pscustomobject]@{NetworkCategory='Public'} }
function Get-NetFirewallProfile($PolicyStore) {
    if ($PolicyStore -ne 'ActiveStore') { throw 'effective profile required' }
    [pscustomobject]@{Name='Public'; Enabled='False'; DisabledInterfaceAliases=@('PrivateAlias')}
}
function Get-NetTCPConnection {
    foreach ($a in @('0.0.0.0','::','127.0.0.1','::1','::ffff:127.0.0.1','192.0.2.50','?')) {
        [pscustomobject]@{LocalPort=50008;OwningProcess=42;State='Listen';LocalAddress=$a}
    }
    foreach ($p in @(10002,10003,10004)) {
        [pscustomobject]@{LocalPort=$p;OwningProcess=$p;State='Listen';LocalAddress='::'}
    }
    [pscustomobject]@{LocalPort=50005;OwningProcess=42;State='Established'
                     LocalAddress='192.0.2.50';RemoteAddress='192.0.2.17'}
}
function Get-NetUDPEndpoint {
    [pscustomobject]@{LocalPort=50006;OwningProcess=42;LocalAddress='::'}
}
""" + tail, encoding='utf-8')
            return subprocess.run([exe, '-NoProfile', '-NonInteractive', '-File', str(fixture)],
                                  cwd=folder, text=True, capture_output=True, timeout=20)

    def test_listeners_profile_and_peer_classification(self):
        proc = self.simulate('& ./Get-OshskyLocalScope.ps1 -AdditionalPort 10002 -OwnerId 10003')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertNotIn('192.0.2.', proc.stdout)
        self.assertNotIn('PrivateAlias', proc.stdout)
        self.assertEqual(data['categories'], ['Public'])
        self.assertEqual(data['firewall'][0]['enabled'], 'False')
        self.assertEqual(data['firewall'][0]['excludedInterfaces'], 1)
        rows = data['endpoints']
        self.assertEqual([r['local'] for r in rows if r['port'] == 50008],
                         ['wildcard'] * 2 + ['loopback'] * 3 + ['non_loopback', 'unknown'])
        self.assertEqual({r['port'] for r in rows}, {50005, 50006, 50008, 10002, 10003})
        self.assertEqual(rows[-2]['peer'], 'non_loopback')
        self.assertEqual(rows[-1]['protocol'], 'UDP')

    def test_no_listeners_is_only_an_empty_snapshot(self):
        proc = self.simulate('function Get-NetTCPConnection {}\nfunction Get-NetUDPEndpoint {}\n'
                             '& ./Get-OshskyLocalScope.ps1')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)['endpoints'], [])

    def test_inventory_failure_is_visible(self):
        proc = self.simulate("function Get-NetFirewallProfile { throw 'denied' }\n"
                             "& ./Get-OshskyLocalScope.ps1")
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(proc.stdout.strip())


if __name__ == '__main__':
    unittest.main()
