import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest import mock


path = Path(__file__).resolve().parents[2] / "scripts" / "check_worker_service.py"
spec = importlib.util.spec_from_file_location("check_worker_service", path)
service_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service_check)


def response(**overrides):
    values = {
        "LoadState": "loaded", "ActiveState": "active", "SubState": "running",
        "MainPID": "123", "NRestarts": "0", "NeedDaemonReload": "no",
        "Result": "success", "User": "formationai-worker",
        "Group": "formationai-worker", "SupplementaryGroups": "kvm",
        "DevicePolicy": "closed",
        "DeviceAllow": "char-rtc r\nDeviceAllow=/dev/null rw\nDeviceAllow=/dev/kvm rw",
        "IPAddressDeny": "0.0.0.0/0 ::/0", "IPAddressAllow": "127.0.0.0/8 ::1/128",
        "ProtectSystem": "strict", "ProtectHome": "yes",
        "InaccessiblePaths": "/run/docker.sock /var/run/docker.sock /var/lib/docker",
        "NoNewPrivileges": "yes", "MemoryMax": str(1024 * 1024 * 1024),
        "MemorySwapMax": "0", "TasksMax": "128",
        "LimitFSIZE": str(512 * 1024 * 1024),
        "CPUQuotaPerSecUSec": "1s", "CapabilityBoundingSet": "",
        "AmbientCapabilities": "", "ProtectKernelTunables": "yes",
        "ProtectKernelModules": "yes", "ProtectKernelLogs": "yes",
        "ProtectControlGroups": "yes", "ProtectClock": "yes",
        "ProtectHostname": "yes", "ProtectProc": "invisible",
        "ProcSubset": "pid", "RestrictSUIDSGID": "yes",
        "RestrictRealtime": "yes", "RestrictNamespaces": "yes",
        "LockPersonality": "yes", "SystemCallArchitectures": "native",
        "RestrictAddressFamilies": "AF_INET AF_INET6 AF_UNIX",
        "LimitNOFILE": "1024", "LimitCORE": "0",
    }
    values.update(overrides)
    return subprocess.CompletedProcess([], 0, "\n".join(f"{k}={v}" for k, v in values.items()))


UNIT_PATH = (
    Path(__file__).resolve().parents[2] / "services" / "worker" / "systemd"
    / "formationai-worker.service"
)


class WorkerServiceCheckTests(unittest.TestCase):
    @mock.patch.object(service_check.time, "sleep")
    @mock.patch.object(service_check.subprocess, "run")
    def test_running_service_is_observed_without_mutation(self, run, sleep):
        run.return_value = response()
        service_check.check_service()
        self.assertEqual(run.call_count, 4)
        self.assertEqual(sleep.call_count, 3)
        self.assertEqual(run.call_args.args[0][:3], [
            "systemctl", "show", "formationai-worker.service",
        ])

    @mock.patch.object(service_check.time, "sleep")
    @mock.patch.object(service_check.subprocess, "run")
    def test_stale_or_unhealthy_service_fails(self, run, sleep):
        for state in (
            {"NeedDaemonReload": "yes"}, {"ActiveState": "inactive"},
            {"SubState": "failed"}, {"MainPID": "0"}, {"Result": "exit-code"},
            {"LoadState": "not-found"},
        ):
            with self.subTest(state=state):
                run.return_value = response(**state)
                with self.assertRaises(ValueError):
                    service_check.check_service()
        sleep.assert_not_called()

    @mock.patch.object(service_check.time, "sleep")
    @mock.patch.object(service_check.subprocess, "run")
    def test_missing_effective_hardening_fails_closed(self, run, sleep):
        for drift in (
            {"User": "root"},
            {"DevicePolicy": "auto"},
            {"IPAddressDeny": ""},
            {"IPAddressDeny": "0.0.0.0/0"},
            {"IPAddressAllow": "127.0.0.0/8"},
            {"IPAddressAllow": "127.0.0.0/8evil ::1/128"},
            {"IPAddressAllow": "127.0.0.0/8 ::1/128 0.0.0.0/0"},
            {"DeviceAllow": "/dev/kvm rwx /dev/null rw"},
            {"DeviceAllow": "/dev/kvm rw /dev/null rw /dev/sda rw"},
            {"InaccessiblePaths": "/run/docker.sock-extra /var/run/docker.sock /var/lib/docker"},
            {"ProtectSystem": "full"},
            {"InaccessiblePaths": "/run/docker.sock"},
            {"MemoryMax": "0"},
            {"TasksMax": "unlimited"},
            {"LimitFSIZE": "unlimited"},
            {"CPUQuotaPerSecUSec": "infinity"},
            {"CapabilityBoundingSet": "CAP_SYS_ADMIN"},
            {"RestrictNamespaces": "no"},
            {"RestrictAddressFamilies": "AF_INET AF_INET6 AF_UNIX AF_PACKET"},
        ):
            with self.subTest(drift=drift):
                run.return_value = response(**drift)
                with self.assertRaisesRegex(ValueError, "hardening"):
                    service_check.check_service()
        sleep.assert_not_called()

    @mock.patch.object(service_check.time, "sleep")
    @mock.patch.object(service_check.subprocess, "run")
    def test_restart_or_process_change_fails(self, run, sleep):
        for changed in ({"NRestarts": "1"}, {"MainPID": "124"}):
            with self.subTest(changed=changed):
                run.side_effect = [response(), response(**changed)]
                with self.assertRaisesRegex(ValueError, "restarted"):
                    service_check.check_service()

    @mock.patch.object(service_check.subprocess, "run")
    def test_missing_duplicate_or_malformed_properties_fail(self, run):
        for output in ("LoadState=loaded", response().stdout + "\nMainPID=1",
                       response(MainPID="-1").stdout):
            with self.subTest(output=output):
                run.return_value = subprocess.CompletedProcess([], 0, output)
                with self.assertRaises(ValueError):
                    service_check.read_service()

    @mock.patch.object(service_check.subprocess, "run")
    def test_systemctl_failure_returns_error(self, run):
        run.side_effect = subprocess.TimeoutExpired("systemctl", 10)
        self.assertEqual(service_check.main(), 1)

    def test_unit_denies_host_credentials_and_docker_socket(self):
        unit = UNIT_PATH.read_text(encoding="utf-8")
        required = (
            "User=formationai-worker",
            "Group=formationai-worker",
            "DevicePolicy=closed",
            "DeviceAllow=/dev/kvm rw",
            "DeviceAllow=/dev/null rw",
            "IPAddressDeny=any",
            "IPAddressAllow=127.0.0.0/8",
            "IPAddressAllow=::1/128",
            "InaccessiblePaths=/run/docker.sock /var/run/docker.sock /var/lib/docker",
            "NoNewPrivileges=yes",
            "ProtectSystem=strict",
            "ProtectHome=yes",
            "PrivateTmp=yes",
            "CapabilityBoundingSet=",
            "AmbientCapabilities=",
            "RestrictNamespaces=yes",
            "MemorySwapMax=0",
            "MemoryMax=1G",
            "TasksMax=128",
            "LimitFSIZE=512M",
            "LimitCORE=0",
        )
        for directive in required:
            with self.subTest(directive=directive):
                self.assertIn(directive, unit)
        self.assertIn("InaccessiblePaths=/run/docker.sock /var/run/docker.sock", unit)
        self.assertNotIn("ExecStart=/bin", unit)


if __name__ == "__main__":
    unittest.main()
