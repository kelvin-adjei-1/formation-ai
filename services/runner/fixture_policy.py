import hashlib
import hmac
from pathlib import Path
import re

FIXTURE_COMMIT = "f580fac0b410b9e143ad17afefcb4731a9b7e667"
PATCH_FILE = Path(__file__).with_name("preview.patch")
MAX_PATCH_BYTES = 64 * 1024
OPERATION = "apply_approved_patch_and_run_fixture_tests"
POLICY_VERSION = 1


class InvalidArtifact(ValueError):
    pass


def validate_fixture_artifact(base_commit, artifact_hash, patch):
    if base_commit != FIXTURE_COMMIT or not isinstance(patch, str):
        raise InvalidArtifact("Fixture artifact identity is invalid.")
    if not isinstance(artifact_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", artifact_hash):
        raise InvalidArtifact("Fixture artifact hash is invalid.")
    if len(patch) > MAX_PATCH_BYTES:
        raise InvalidArtifact("Fixture patch exceeds the size limit.")
    try:
        patch_bytes = patch.encode("utf-8")
    except UnicodeEncodeError as error:
        raise InvalidArtifact("Fixture patch must be valid UTF-8.") from error
    if len(patch_bytes) > MAX_PATCH_BYTES:
        raise InvalidArtifact("Fixture patch exceeds the size limit.")
    if not hmac.compare_digest(hashlib.sha256(patch_bytes).hexdigest(), artifact_hash):
        raise InvalidArtifact("Fixture artifact hash does not match the patch.")
    allowed_patch = PATCH_FILE.read_bytes().replace(b"\r\n", b"\n").rstrip(b"\n") + b"\n"
    if patch_bytes != allowed_patch:
        raise InvalidArtifact("Only the exact pinned fixture patch is allowed.")
    return patch_bytes


def validate_claim_artifact(claim):
    if not isinstance(claim, dict):
        raise InvalidArtifact("Job claim must be an object.")
    version = claim.get("policyVersion")
    if claim.get("operation") != OPERATION or type(version) is not int or version != POLICY_VERSION:
        raise InvalidArtifact("Job operation or policy version is unsupported.")
    return validate_fixture_artifact(
        claim.get("baseCommit"), claim.get("artifactHash"), claim.get("patch")
    )
