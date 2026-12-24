"""Executable fingerprint must describe the selected opened file, not a namesake."""
import hashlib
import os
import subprocess
import sys
import textwrap
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import toolchain

class ToolIdentityTests(unittest.TestCase):
    def test_substituted_open_handle_is_rejected_before_fingerprinting(self):
        with tempfile.TemporaryDirectory() as tmp:
            selected=Path(tmp)/'selected.exe'; other=Path(tmp)/'other.exe'
            magic=b'MZ00' if os.name=='nt' else b'\x7fELF'
            selected.write_bytes(magic+b'AAAA');other.write_bytes(magic+b'BBBB')
            # Return an already-open same-size regular-file descriptor to both APIs.
            with other.open('rb') as substituted:
                with patch('builtins.open', return_value=substituted), patch('io.open', return_value=substituted), patch('toolchain.subprocess.Popen') as start:
                    with self.assertRaisesRegex(ValueError,'changed before'):
                        toolchain.inspect_executable(selected)
                start.assert_not_called()

    def test_open_descriptor_metadata_change_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            selected=Path(tmp)/'selected.exe'; selected.write_bytes((b'MZ00' if os.name=='nt' else b'\x7fELF')+b'fixture')
            real_fstat=os.fstat; calls=0
            def changed(fd):
                nonlocal calls
                calls+=1
                current=real_fstat(fd)
                if calls==2:
                    class Observed:
                        def __getattr__(self,key):
                            return getattr(current,key)+(1 if key=='st_ctime_ns' else 0)
                    return Observed()
                return current
            with patch('toolchain.os.fstat',side_effect=changed):
                with self.assertRaisesRegex(ValueError,'changed during'):
                    toolchain.inspect_executable(selected)

    def test_unchanged_native_fixture_digest_exact(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'fixture.exe';b=(b'MZ00' if os.name=='nt' else b'\x7fELF')+b'not-a-real-tool';p.write_bytes(b)
            self.assertEqual(toolchain.inspect_executable(p),(p,hashlib.sha256(b).hexdigest()))

    @unittest.skipUnless(hasattr(os, 'mkfifo') and hasattr(os, 'O_NONBLOCK'), 'POSIX FIFO required')
    def test_replaced_executable_fifo_returns_without_launch_or_hang(self):
        # Actual FIFO with no writer substituted just before opening. A separate
        # process and timeout make the old blocking behavior a bounded test failure.
        script = textwrap.dedent("""
            import contextlib, hashlib, io, json, os, tempfile
            from pathlib import Path
            from unittest.mock import patch
            import toolchain
            with tempfile.TemporaryDirectory() as directory:
                chosen = Path(directory) / 'LOOT.exe'
                stable = Path(directory) / 'Stable.exe'
                fixture = b'\\x7fELFfixture-not-real-tool'
                for path in (chosen, stable):
                    path.write_bytes(fixture)
                real_open = open
                def replace_then_open(path, *args, **kwargs):
                    if Path(path) == chosen:
                        chosen.unlink()
                        os.mkfifo(chosen)
                    return real_open(path, *args, **kwargs)
                stderr = io.StringIO()
                with patch('builtins.open', side_effect=replace_then_open), patch('io.open', side_effect=replace_then_open), patch('toolchain.subprocess.Popen') as start, contextlib.redirect_stderr(stderr):
                    result = toolchain.main(['loot', str(chosen)])
                start.assert_not_called()
                assert result == 2
                assert json.loads(stderr.getvalue()) == {'status': 'tool-not-launched', 'error_type': 'ValueError'}
                assert toolchain.inspect_executable(stable)[1] == hashlib.sha256(fixture).hexdigest()
                assert stable.read_bytes() == fixture
        """)
        result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True,
                                timeout=5, cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(result.returncode, 0, result.stderr)
