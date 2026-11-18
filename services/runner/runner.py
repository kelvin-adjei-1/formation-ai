from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import uuid

from fixture_policy import FIXTURE_COMMIT, PATCH_FILE, InvalidArtifact, validate_fixture_artifact

FIXTURE_BUNDLE = Path("/opt/fixture/sample-api.bundle")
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

    if preview.get("source") != "fixture-template":
        raise InvalidPreview("Only the exact pinned fixture preview can be run.")
    try:
        patch = validate_fixture_artifact(
            preview.get("baseCommit"), preview.get("diffHash"), preview.get("diff")
        )
    except InvalidArtifact as error:
        raise InvalidPreview("Only the exact pinned fixture preview can be run.") from error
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
    with ExitStack() as stack:
        stdin = subprocess.DEVNULL
        if input_bytes is not None:
            input_file = stack.enter_context(tempfile.TemporaryFile())
            input_file.write(input_bytes)
            input_file.seek(0)
            stdin = input_file
        process = subprocess.Popen(
            arguments, cwd=cwd, stdin=stdin, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, bufsize=0,
        )
        assert process.stdout is not None
        tail = bytearray()
        read_errors = []

        def capture():
            try:
                with process.stdout:
                    while chunk := process.stdout.read(8192):
                        tail.extend(chunk)
                        if len(tail) > MAX_OUTPUT_BYTES:
                            del tail[:-MAX_OUTPUT_BYTES]
            except OSError as error:
                read_errors.append(error)

        reader = threading.Thread(target=capture, daemon=True)
        try:
            reader.start()
            timed_out = False
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            if reader.ident is not None:
                reader.join(timeout=2)

        if reader.is_alive():
            raise RuntimeError("Command output did not close after the process exited.")
        if read_errors:
            raise RuntimeError("Failed to capture command output.") from read_errors[0]
        text = bytes(tail).decode("utf-8", errors="replace")
        output = text.encode("utf-8")[-MAX_OUTPUT_BYTES:].decode("utf-8", errors="ignore")
        if timed_out:
            raise RuntimeError(f"Command timed out: {' '.join(arguments)}\n{output}")
        if process.returncode:
            raise RuntimeError(f"Command failed ({process.returncode}): {' '.join(arguments)}\n{output}")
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
