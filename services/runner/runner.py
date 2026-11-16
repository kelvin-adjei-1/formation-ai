import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

FIXTURE_COMMIT = "f580fac0b410b9e143ad17afefcb4731a9b7e667"
FIXTURE_BUNDLE = Path("/opt/fixture/sample-api.bundle")
PATCH_FILE = Path(__file__).with_name("preview.patch")
MAX_INPUT_BYTES = 64 * 1024
MAX_OUTPUT_BYTES = 12 * 1024


class InvalidPreview(ValueError):
    pass


def load_preview(stream):
    raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise InvalidPreview("Preview input exceeds the size limit.")
    try:
        preview = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InvalidPreview("Preview input must be valid JSON.") from error
    if not isinstance(preview, dict):
        raise InvalidPreview("Preview input must be an object.")

    patch = PATCH_FILE.read_bytes().replace(b"\r\n", b"\n").rstrip(b"\n") + b"\n"
    patch_hash = hashlib.sha256(patch).hexdigest()
    if (
        preview.get("source") != "fixture-template"
        or preview.get("baseCommit") != FIXTURE_COMMIT
        or preview.get("diff") != patch.decode("utf-8")
        or preview.get("diffHash") != patch_hash
    ):
        raise InvalidPreview("Only the exact pinned fixture preview can be run.")
    if (
        isinstance(preview.get("planVersion"), bool)
        or not isinstance(preview.get("planVersion"), int)
        or preview["planVersion"] < 1
        or not isinstance(preview.get("planHash"), str)
        or len(preview["planHash"]) != 64
        or any(character not in "0123456789abcdef" for character in preview["planHash"])
    ):
        raise InvalidPreview("Preview plan identity is invalid.")
    try:
        uuid.UUID(preview["runId"])
    except (KeyError, TypeError, ValueError) as error:
        raise InvalidPreview("Preview run identity is invalid.") from error
    return patch


def run_command(arguments, cwd=None, input_bytes=None, timeout=30):
    try:
        result = subprocess.run(
            arguments,
            cwd=cwd,
            input=input_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        output = (error.stdout or b"")[-MAX_OUTPUT_BYTES:].decode("utf-8", errors="replace")
        raise RuntimeError(f"Command timed out: {' '.join(arguments)}\n{output}") from error
    output = result.stdout[-MAX_OUTPUT_BYTES:].decode("utf-8", errors="replace")
    if result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(arguments)}\n{output}")
    return output


def run_preview(patch):
    with tempfile.TemporaryDirectory(prefix="formationai-") as directory:
        repository = Path(directory) / "fixture"
        run_command(["git", "clone", "--quiet", "--no-checkout", str(FIXTURE_BUNDLE), str(repository)])
        run_command(
            ["git", "-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", FIXTURE_COMMIT],
            cwd=repository,
        )
        run_command(["git", "apply", "--check", "-"], cwd=repository, input_bytes=patch)
        run_command(["git", "apply", "-"], cwd=repository, input_bytes=patch)
        output = run_command(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=repository,
            timeout=45,
        )
    return output


def main():
    try:
        patch = load_preview(sys.stdin.buffer)
        output = run_preview(patch)
    except (InvalidPreview, OSError, RuntimeError) as error:
        print(f"Runner failed: {error}", file=sys.stderr)
        return 1
    print(output, end="")
    print("PASS: pinned approved preview applied and fixture tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
