"""Prove the local review artifacts retain scope, checkpoints and explicit approval."""

from copy import deepcopy
import subprocess

import pytest

from scripts.v4_local_research_review import approve, digest, prepare, review, verify, write_new


@pytest.fixture
def proposal():
    return {"title": "Synthetic covariance review", "affected_files": ["n_crash/robust_covariance.py"],
            "proposed_change": "Review the formula for fixed-scaling covariance influence.",
            "mathematical_justification": "Recalculate the anchored center, then compare leave-one-out covariance.",
            "suggested_tests": ["Use a paired heavy-tailed fixture with an independently recomputed covariance."]}


@pytest.fixture
def repository(tmp_path):
    folder = tmp_path / "source"
    folder.mkdir()
    (folder / "n_crash").mkdir()
    (folder / "n_crash/robust_covariance.py").write_text("fixture = True\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    subprocess.run(["git", "add", "n_crash/robust_covariance.py"], cwd=folder, check=True)
    subprocess.run(["git", "-c", "user.name=Synthetic Reviewer", "-c", "user.email=synthetic@fixture.local",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "Disposable baseline"], cwd=folder, check=True)
    return folder


def test_review_approval_binds_exact_checkpoint_and_preserves_source(proposal, repository, tmp_path):
    prepared = prepare(proposal, root=repository)
    reviewed = review(prepared, prepared["packet_sha256"], "Fixture reviewer", "recommend_approval",
                      "A separate derivation reconstructed the identity.", root=repository)
    with pytest.raises(ValueError, match="different named human"):
        approve(reviewed, reviewed["review_sha256"], "fixture reviewer", root=repository)
    approved = approve(reviewed, reviewed["review_sha256"], "Fixture approver", root=repository)
    assert verify(approved, root=repository) and approved["status"] == "approved_proposal"
    assert approved["review_packet"]["source_checkpoint"] == approved["review_packet"]["rollback_checkpoint"]
    destination = tmp_path / "approved.json"
    write_new(destination, approved)
    with pytest.raises(FileExistsError):
        write_new(destination, prepared)
    assert subprocess.check_output(["git", "status", "--short"], cwd=repository) == b""


@pytest.mark.parametrize("path", ["data/research.sqlite3", "../n_crash/main.py", "n_crash/../tests/test_a.py"])
def test_untrusted_review_paths_stay_in_the_source_allowlist(path, proposal, repository):
    with pytest.raises(ValueError, match="relative Python paths"):
        prepare(dict(proposal, affected_files=[path]), root=repository)


def test_resealed_inventory_forgery_and_unsubstantiated_approval_are_rejected(proposal, repository):
    original = prepare(proposal, root=repository)
    false_files = deepcopy(original)
    false_files["review_packet"]["files"][proposal["affected_files"][0]] = "0"*40
    false_files["packet_sha256"] = digest(false_files["review_packet"])
    with pytest.raises(ValueError, match="source checkpoint"):
        verify(false_files, root=repository)
    with pytest.raises(ValueError, match="reported review status"):
        verify(dict(original, status="approved_proposal"), root=repository)
