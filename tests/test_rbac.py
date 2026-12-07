import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from daphne.rbac import RbacService


def make_rbac():
    return RbacService(
        {
            "roles": {
                "admin": {"permissions": ["*"]},
                "standard_group": {"permissions": ["convert_link"]},
            },
            "users": {111: "admin"},
            "chats": {-100: "standard_group"},
        }
    )


class TestRbacService(unittest.TestCase):
    def test_is_admin(self):
        rbac = make_rbac()
        self.assertTrue(rbac.is_admin(111))
        self.assertFalse(rbac.is_admin(222))

    def test_load_non_utf8_file_falls_back_to_default(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_toml = Path(tmpdir) / "rbac.toml"
            bad_toml.write_bytes(b"\xe9")
            with patch("daphne.rbac.rbac_config", return_value=None):
                rbac = RbacService.load(str(bad_toml))
        self.assertIsInstance(rbac, RbacService)
        self.assertEqual(rbac.users, {})
        self.assertEqual(rbac.chats, {})


if __name__ == "__main__":
    unittest.main()
