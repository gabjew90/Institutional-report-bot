"""2026-10-12 pulse fixes. The validator names an economic event only as a
whole word ("Hormuz shipping" read as PPI and "SpaceX" as PCE, failing the
Omnipulse draft twice), and STEP 6 pushes every artifact in one list."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from scripts.pulse_draft_validate import _names_event  # noqa: E402


def test_event_names_are_whole_words():
    assert not _names_event("HORMUZ SHIPPING FLOWS", "PPI")
    assert not _names_event("SPACEX RAISED $40BN", "PCE")
    assert not _names_event("THE MECHANISM IS PESSIMISM", "ISM")
    assert _names_event("SEPTEMBER PPI ROSE 0.1%", "PPI")
    assert _names_event("CORE PCE, 3.0% Y/Y", "PCE")
    assert _names_event("ISM SERVICES 54.5", "ISM")
    assert _names_event("RETAIL SALES ROSE", "RETAIL SALES")


def test_publish_carries_every_artifact_the_fire_can_produce():
    """2026-10-12: the routine pushed only the pulse; the driver trail,
    lint report and adversarial verdict never reached the branch. One list
    in code decides what `publish` sends (tests/test_pulse_push.py pushes
    it to a repository); the driver trail and the step log are added by
    publish itself."""
    from scripts import pulse_driver as PD
    dests = {dest for _name, dest, _req in PD.PUSH_FILES}
    for want in ("pulse-output/pending/{ts}.md", "pulse-output/pending-adjudications/{ts}.json",
                 "pulse-output/lint/{ts}.json", "pulse-output/adversarial/{ts}.json",
                 "pulse-output/drafts/{ts}.md", "pulse-output/stitched/{ts}.md"):
        assert want in dests, want
    required = [name for name, _dest, req in PD.PUSH_FILES if req]
    assert required == ["final_with_frontmatter.md", "adjudication.json"]
