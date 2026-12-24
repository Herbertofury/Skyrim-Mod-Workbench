import builtins
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

class InputSourceTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'posix', 'POSIX special-file coverage')
    def test_export_and_manifest_fifo_fail_without_waiting_for_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'input';os.mkfifo(path)
            for command,status in [('workbench.py','invalid-input'),('mo2_profile.py','invalid-mo2-export')]:
                with self.subTest(command=command):
                    result=subprocess.run([sys.executable,str(ROOT/command),str(path)],capture_output=True,text=True,timeout=2)
                    self.assertEqual(result.returncode,2);self.assertEqual(result.stdout,'')
                    self.assertEqual(json.loads(result.stderr)['status'],status)
    def test_regular_file_boundary_and_invalid_limits(self):
        from input_files import read_bounded
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'input';path.write_bytes(b'abcd')
            self.assertEqual(read_bounded(path,4),b'abcd')
            for limit in (3,-1,True,1.5):
                with self.subTest(limit=limit),self.assertRaises(ValueError):read_bounded(path,limit)
            path.write_bytes(b'');self.assertEqual(read_bounded(path,0),b'')
    @unittest.skipUnless(os.name == 'posix', 'symlink creation permissions vary on Windows')
    def test_regular_file_symlink_preserved(self):
        from input_files import read_bounded
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'file';path.write_bytes(b'abc');link=Path(tmp)/'link';link.symlink_to(path)
            self.assertEqual(read_bounded(link,3),b'abc')
    def test_growth_beyond_bound_is_rejected_after_read(self):
        from input_files import read_bounded
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'file';path.write_bytes(b'abcde')
            # Both observations agree but the reader obtains more bytes.
            reported = Mock(st_mode=0o100600, st_size=0)
            with patch.object(Path,'stat',return_value=reported),patch('input_files.os.fstat',return_value=reported):
                with self.assertRaisesRegex(ValueError,'byte limit'):read_bounded(path,4)

    def test_selected_regular_file_replaced_before_open_is_refused(self):
        from input_files import read_bounded
        with tempfile.TemporaryDirectory() as tmp:
            selected = Path(tmp) / 'selected'
            replacement = Path(tmp) / 'replacement'
            selected.write_bytes(b'first')
            replacement.write_bytes(b'other')
            def replaced_open(path, *args, **kwargs):
                self.assertEqual(path, selected)
                os.replace(replacement, selected)
                return builtins.open(path, *args, **kwargs)
            with patch('input_files.open', side_effect=replaced_open, create=True):
                with self.assertRaisesRegex(ValueError, 'changed before reading'):
                    read_bounded(selected, 5)
            self.assertEqual(selected.read_bytes(), b'other')

    @unittest.skipUnless(os.name == 'posix', 'symlink creation permissions vary on Windows')
    def test_selected_symlink_retargeted_before_open_is_refused(self):
        from input_files import read_bounded
        with tempfile.TemporaryDirectory() as tmp:
            original = Path(tmp) / 'original'
            replacement = Path(tmp) / 'replacement'
            link = Path(tmp) / 'link'
            original.write_bytes(b'first')
            replacement.write_bytes(b'other')
            link.symlink_to(original)
            def replaced_open(path, *args, **kwargs):
                link.unlink()
                link.symlink_to(replacement)
                return builtins.open(path, *args, **kwargs)
            with patch('input_files.open', side_effect=replaced_open, create=True):
                with self.assertRaisesRegex(ValueError, 'changed before reading'):
                    read_bounded(link, 5)
            self.assertEqual(original.read_bytes(), b'first')
            self.assertEqual(read_bounded(link, 5), b'other')

    def test_selected_regular_file_replaced_before_final_stat_is_refused(self):
        from input_files import read_bounded
        with tempfile.TemporaryDirectory() as tmp:
            selected = Path(tmp) / 'selected'
            replacement = Path(tmp) / 'replacement'
            selected.write_bytes(b'first')
            replacement.write_bytes(b'other')
            original_stat = Path.stat
            calls = 0
            def replaced_stat(path, *args, **kwargs):
                nonlocal calls
                if path == selected:
                    calls += 1
                    if calls == 2:
                        os.replace(replacement, selected)
                return original_stat(path, *args, **kwargs)
            with patch.object(Path, 'stat', replaced_stat):
                with self.assertRaisesRegex(ValueError, 'changed during reading'):
                    read_bounded(selected, 5)
            self.assertEqual(calls, 2)
            self.assertEqual(selected.read_bytes(), b'other')

    def test_selected_regular_file_grows_within_limit_before_open_is_refused(self):
        from input_files import read_bounded
        with tempfile.TemporaryDirectory() as tmp:
            selected = Path(tmp) / 'selected'
            selected.write_bytes(b'first')
            def grown_open(path, *args, **kwargs):
                selected.write_bytes(b'first-more')
                return builtins.open(path, *args, **kwargs)
            with patch('input_files.open', side_effect=grown_open, create=True):
                with self.assertRaisesRegex(ValueError, 'changed before reading'):
                    read_bounded(selected, 20)
            self.assertEqual(selected.read_bytes(), b'first-more')

    def test_same_file_changed_during_read_is_refused(self):
        from input_files import read_bounded
        with tempfile.TemporaryDirectory() as tmp:
            selected = Path(tmp) / 'selected'
            selected.write_bytes(b'first')
            before = selected.stat()
            original_fstat = os.fstat
            calls = 0
            def changed_fstat(fd):
                nonlocal calls
                calls += 1
                if calls == 2:
                    selected.write_bytes(b'other')
                    os.utime(selected, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
                return original_fstat(fd)
            with patch('input_files.os.fstat', side_effect=changed_fstat):
                with self.assertRaisesRegex(ValueError, 'changed during reading'):
                    read_bounded(selected, 5)
            self.assertEqual(calls, 2)
            self.assertEqual(selected.read_bytes(), b'other')
