import os
import plistlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'skills/team/scripts'))
from teamlib import wakes


class LaunchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / 'some repo %'
        self.repo.mkdir()
        self.label = None
        self.fail = False
        for ctx in (patch.dict(os.environ, {'HOME': tmp.name}), patch('teamlib.launchd.run', self.launchctl)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.driver = wakes.Launchd()

    def launchctl(self, args, **kw):
        status, out = 0, ''
        if args[1] == 'bootstrap':
            if self.fail:
                status = 5
            else:
                self.label = plistlib.loads(Path(args[-1]).read_bytes())['Label']
        elif args[1] == 'list':
            out = f'-\t0\t{self.label}\n' if self.label else ''
        elif args[1] == 'bootout':
            self.assertTrue(args[-1].endswith('/' + self.label))
            self.label = None
        else:
            self.failTest(args)
        return subprocess.CompletedProcess(args, status, out, 'bootstrap refused' if status else '')

    def test_arm_drift_cancel_and_repo_scope(self):
        line = self.driver.definition(self.repo, '12345678', 300)
        self.driver.add(self.repo, '12345678', line)
        path = self.driver.path(self.repo, '12345678')
        job = plistlib.loads(path.read_bytes())
        self.assertEqual(job['StartInterval'], 300)
        self.assertEqual(job['ProgramArguments'], ['/bin/sh', str(wakes.script_path(self.repo, '12345678'))])
        self.assertEqual(self.driver.entries(self.repo), {'12345678': line})
        self.assertFalse(self.driver.entries(self.repo.parent))
        path.write_text('broken')
        self.assertNotEqual(self.driver.entries(self.repo).get('12345678'), line)
        path.unlink()
        self.assertIn('12345678', self.driver.entries(self.repo))
        self.driver.remove(self.repo, '12345678')
        self.assertFalse(self.driver.entries(self.repo))

    def test_failed_install_and_unloaded_job(self):
        line = self.driver.definition(self.repo, '12345678', 3600)
        self.fail = True
        with self.assertRaisesRegex(wakes.TeamError, 'bootstrap refused'):
            self.driver.add(self.repo, '12345678', line)
        path = self.driver.path(self.repo, '12345678')
        self.assertFalse(path.exists())
        path.write_text(line)
        self.assertNotEqual(self.driver.entries(self.repo).get('12345678'), line)
        self.driver.remove(self.repo, '12345678')
        self.assertFalse(path.exists())

    def test_probe_requires_execution_and_removes_stalled_job(self):
        with patch.object(wakes, 'scheduler', return_value=self.driver), \
             patch.object(wakes.time, 'monotonic', side_effect=[0, 21]):
            with self.assertRaisesRegex(wakes.TeamError, 'did not execute'):
                wakes.probe_scheduler(self.repo)
        self.assertFalse(self.driver.entries(self.repo))
        self.assertFalse(list((self.repo / '.team/wakes').iterdir()))

    def test_probe_checks_execution_in_repo_without_an_agent(self):
        def bootstrap(repo, wid, line):
            subprocess.run(plistlib.loads(line.encode())['ProgramArguments'], check=True)
        with patch.object(wakes, 'scheduler', return_value=self.driver), \
             patch.object(self.driver, 'add', side_effect=bootstrap):
            self.assertEqual(wakes.probe_scheduler(self.repo), 'launchd')
        self.assertFalse(list((self.repo / '.team/wakes').iterdir()))

    def test_platform_selection_preserves_old_cron_records(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(sys, 'platform', 'darwin'):
            self.assertIsInstance(wakes.scheduler(self.repo), wakes.Launchd)
            self.assertIsInstance(wakes.scheduler(self.repo, {'type': 'every'}), wakes.Cron)
        with patch.object(sys, 'platform', 'linux'):
            self.assertIsInstance(wakes.scheduler(self.repo), wakes.Cron)
