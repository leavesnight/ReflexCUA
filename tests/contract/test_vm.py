from unittest import TestCase

from vmcheck import check, validate_vm


class VM(TestCase):
    def test_loopback(self):
        info = 'VMState="running"\nForwarding(0)="SSH,tcp,127.0.0.1,2222,10.0.2.15,22"'
        validate_vm(info, 2222)
        for broken in ("running", "127.0.0.1", "2222"):
            with self.assertRaises(RuntimeError):
                validate_vm(info.replace(broken, ""), 2222)

    def test_no_shell_or_traversal(self):
        for folder in ("../tmp", "x;pwd", "-o", "$HOME"):
            with self.assertRaises(ValueError):
                check("fixture", 2222, folder)
