import unittest

from src.core.enterprise_management import (
    EnterpriseError, EnterpriseManagement, parse_device_policy, parse_users,
    validate_component)

POLICY = """
Device Owner:
  ComponentInfo{com.example.dpc/com.example.dpc.AdminReceiver}
Profile Owner (User 10):
  ComponentInfo{com.work.dpc/com.work.dpc.AdminReceiver}
Restrictions: no_install_unknown_sources no_debugging_features
"""
USERS = """Users:
        UserInfo{0:Owner:4c13} running
        UserInfo{10:Pracovní:30} running
"""


class FakeRunner:
    def __init__(self, accounts=False, owner=False):
        self.commands = []
        self.accounts = accounts
        self.owner = owner

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        joined = " ".join(command)
        out = ""
        if "dumpsys device_policy" in joined:
            out = POLICY if self.owner else "No device owner.\n"
        elif "pm list users" in joined:
            out = USERS
        elif "dumpsys account" in joined:
            out = "Account {name=a, type=com.google}" if self.accounts else "Accounts: 0"
        elif "pm create-user" in joined:
            out = "Success: created user id 11"
        elif "set-profile-owner" in joined or "set-device-owner" in joined:
            out = "Success: Device owner set to component"
        elif "pm remove-user" in joined:
            out = "Success: removed user"
        elif "getprop ro.boot.warranty_bit" in joined:
            out = "0"
        return type("P", (), {"stdout": out, "stderr": "", "returncode": 0})()


class EnterpriseTests(unittest.TestCase):
    def test_parse(self):
        policy = parse_device_policy(POLICY)
        self.assertEqual(policy["device_owner"],
                         "com.example.dpc/com.example.dpc.AdminReceiver")
        self.assertEqual(len(policy["profile_owners"]), 1)
        users = parse_users(USERS)
        self.assertEqual(users[1].user_id, 10)
        self.assertTrue(users[1].is_managed_profile)

    def test_component_validation(self):
        self.assertEqual(validate_component("com.example.dpc/.Admin"),
                         "com.example.dpc/.Admin")
        with self.assertRaises(EnterpriseError):
            validate_component("rm -rf /")

    def test_status(self):
        mgr = EnterpriseManagement("adb", runner=FakeRunner(owner=True))
        status = mgr.status("ABC123")
        self.assertTrue(status.has_device_owner)
        self.assertEqual(len(status.managed_profiles), 1)
        self.assertIn("Knox warranty bit: 0", status.to_text())

    def test_create_profile_requires_confirm(self):
        mgr = EnterpriseManagement("adb", runner=FakeRunner())
        with self.assertRaises(EnterpriseError):
            mgr.create_work_profile("ABC123", "com.example.dpc/.Admin")

    def test_create_profile_existing_blocked(self):
        mgr = EnterpriseManagement("adb", runner=FakeRunner())
        with self.assertRaises(EnterpriseError):
            mgr.create_work_profile("ABC123", "com.example.dpc/.Admin",
                                    confirm=True)

    def test_device_owner_typed_and_accounts(self):
        mgr = EnterpriseManagement("adb", runner=FakeRunner(accounts=True))
        with self.assertRaises(EnterpriseError):
            mgr.set_device_owner("ABC123", "com.example.dpc/.Admin", "ano")
        with self.assertRaises(EnterpriseError):
            mgr.set_device_owner("ABC123", "com.example.dpc/.Admin",
                                 "DEVICE OWNER")

    def test_factory_reset_guards(self):
        mgr = EnterpriseManagement("adb", runner=FakeRunner(accounts=True))
        with self.assertRaises(EnterpriseError):
            mgr.factory_reset("ABC123", "VYMAZAT", backup_done=True)
        mgr2 = EnterpriseManagement("adb", runner=FakeRunner())
        with self.assertRaises(EnterpriseError):
            mgr2.factory_reset("ABC123", "VYMAZAT", backup_done=False)
        self.assertIn("recovery",
                      mgr2.factory_reset("ABC123", "VYMAZAT", backup_done=True))

    def test_remove_profile(self):
        mgr = EnterpriseManagement("adb", runner=FakeRunner())
        self.assertIn("odebrán", mgr.remove_work_profile(
            "ABC123", 10, "ODEBRAT PROFIL"))
        with self.assertRaises(EnterpriseError):
            mgr.remove_work_profile("ABC123", 0, "ODEBRAT PROFIL")


if __name__ == "__main__":
    unittest.main()
