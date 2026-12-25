"""Per-user recurring wakes in the current macOS GUI login. No daemon or sudo."""
from __future__ import annotations

import hashlib
import os
import plistlib
import re
from pathlib import Path

from .util import TeamError, atomic_write, run


class Launchd:
    name = 'launchd'

    def __init__(self):
        self.domain = f'gui/{os.getuid()}'
        self.directory = Path.home() / 'Library/LaunchAgents'

    @staticmethod
    def prefix(repo: Path) -> str:
        return 'org.backlog-native.team.' + hashlib.sha256(os.fsencode(repo)).hexdigest()[:20] + '.'

    def path(self, repo: Path, wid: str) -> Path:
        if not re.fullmatch('[0-9a-f]{8}', wid):
            raise TeamError('Invalid wake id')
        return self.directory / f'{self.prefix(repo)}{wid}.plist'

    def definition(self, repo: Path, wid: str, seconds: int) -> str:
        script = repo / '.team' / 'wakes' / f'{wid}.sh'
        return plistlib.dumps({'Label': self.path(repo, wid).stem,
                                'ProgramArguments': ['/bin/sh', str(script)],
                                'StartInterval': seconds}).decode()

    @staticmethod
    def ctl(*args: str) -> str:
        result = run(['/bin/launchctl', *args], timeout=15)
        if result.returncode:
            raise TeamError(f'launchctl {args[0]} failed: {result.stderr.strip() or result.returncode}')
        return result.stdout

    def loaded(self, repo: Path) -> set[str]:
        prefix = self.prefix(repo)
        return {label[len(prefix):] for line in self.ctl('list').splitlines() if line.strip()
                for label in [line.split()[-1]] if label.startswith(prefix)}

    def entries(self, repo: Path) -> dict[str, str]:
        prefix = self.prefix(repo)
        loaded = self.loaded(repo)
        installed = {p.stem[len(prefix):] for p in self.directory.glob(prefix + '*.plist')}
        entries = {}
        for wid in loaded | installed:
            if re.fullmatch('[0-9a-f]{8}', wid):
                path = self.path(repo, wid)
                entries[wid] = (path.read_bytes().decode(errors='replace') if wid in loaded & installed
                                else 'not loaded' if wid in installed else 'plist missing')
        return entries

    def add(self, repo: Path, wid: str, line: str) -> None:
        path = self.path(repo, wid)
        if path.exists() or wid in self.loaded(repo):
            raise TeamError(f'LaunchAgent already exists: {path}')
        atomic_write(path, line, 0o600)
        try:
            self.ctl('bootstrap', self.domain, str(path))
        except TeamError:
            path.unlink(missing_ok=True)
            raise

    def remove(self, repo: Path, wid: str) -> None:
        path = self.path(repo, wid)
        loaded = wid in self.loaded(repo)
        # Booting out a job from its own tick can terminate the tick immediately.
        path.unlink(missing_ok=True)
        if loaded:
            self.ctl('bootout', f'{self.domain}/{path.stem}')
