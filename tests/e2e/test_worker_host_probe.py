import importlib.util
from pathlib import Path
import unittest
from unittest import mock


try:
    import resource
except ModuleNotFoundError:
    resource = None

if resource is not None:
    path = Path(__file__).resolve().parents[2] / "scripts" / "worker-systemd-host-probe.py"
    spec = importlib.util.spec_from_file_location("worker_systemd_host_probe", path)
    host_probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(host_probe)
else:
    host_probe = None


@unittest.skipIf(resource is None, "Requires Linux resource limits")
class WorkerHostProbeTests(unittest.TestCase):
    def test_resource_limits_include_file_size(self):
        values = {
            "memory.max": str(host_probe.EXPECTED_MEMORY_MAX),
            "memory.swap.max": host_probe.EXPECTED_MEMORY_SWAP_MAX,
            "pids.max": host_probe.EXPECTED_TASKS_MAX,
            "cpu.max": "100000 100000",
        }
        with mock.patch.object(
            host_probe, "_read_cgroup_file", side_effect=lambda _cgroup, name: values[name],
        ):
            with mock.patch.object(
                host_probe.resource, "getrlimit",
                return_value=(
                    host_probe.EXPECTED_FILE_SIZE_LIMIT,
                    host_probe.EXPECTED_FILE_SIZE_LIMIT,
                ),
            ) as getrlimit:
                host_probe._check_resource_limits(Path("/unused"))
        getrlimit.assert_called_once_with(resource.RLIMIT_FSIZE)

    def test_missing_file_size_limit_fails(self):
        values = {
            "memory.max": str(host_probe.EXPECTED_MEMORY_MAX),
            "memory.swap.max": host_probe.EXPECTED_MEMORY_SWAP_MAX,
            "pids.max": host_probe.EXPECTED_TASKS_MAX,
            "cpu.max": "100000 100000",
        }
        with mock.patch.object(
            host_probe, "_read_cgroup_file", side_effect=lambda _cgroup, name: values[name],
        ):
            with mock.patch.object(
                host_probe.resource, "getrlimit",
                return_value=(resource.RLIM_INFINITY, resource.RLIM_INFINITY),
            ):
                with self.assertRaisesRegex(RuntimeError, "file-size limit"):
                    host_probe._check_resource_limits(Path("/unused"))


if __name__ == "__main__":
    unittest.main()
