import datetime
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.retention.models import Alert, AlertRule

pytestmark = pytest.mark.django_db


def activate(code, **params):
    rule = AlertRule.objects.get(code=code)
    if params:
        rule.params = {**rule.params, **params}
    rule.is_active = True
    rule.save()
    return rule


def run(*args):
    out = StringIO()
    call_command("evaluate_retention_signals", *args, stdout=out)
    return out.getvalue()


def test_initial_rules_exist_and_are_inactive():
    rules = dict(AlertRule.objects.values_list("code", "is_active"))
    assert set(rules) == {
        "consecutive_absences",
        "absence_rate",
        "repeated_lateness",
        "missing_submissions",
        "grade_drop",
    }
    assert not any(rules.values())


def test_nothing_happens_while_rules_are_inactive(world, held_seance):
    held_seance(3, {world.awa_enrollment: "absent"})
    held_seance(1, {world.awa_enrollment: "absent"})
    assert "Aucune règle active" in run()
    assert not Alert.objects.exists()


def test_dry_run_tests_inactive_thresholds_without_writing(world, held_seance):
    held_seance(3, {world.awa_enrollment: "absent"})
    held_seance(1, {world.awa_enrollment: "absent"})
    output = run("--dry-run", "--include-inactive")
    assert "Absences consécutives" in output
    assert not Alert.objects.exists()


class TestConsecutiveAbsences:
    def test_opens_alert_to_handle_with_explained_facts(self, world, held_seance):
        activate("consecutive_absences")
        held_seance(5, {world.awa_enrollment: "present", world.moussa_enrollment: "absent"})
        held_seance(3, {world.awa_enrollment: "absent", world.moussa_enrollment: "present"})
        held_seance(1, {world.awa_enrollment: "absent", world.moussa_enrollment: "present"})
        run()
        alert = Alert.objects.get()
        assert alert.enrollment == world.awa_enrollment
        assert alert.state == "to_handle" and alert.origin == "rule"
        [fact] = alert.facts
        assert fact["rule"] == "consecutive_absences" and fact["values"]["count"] == 2
        assert fact["period"]["from"] and fact["period"]["to"]
        world.awa_enrollment.refresh_from_db()
        assert world.awa_enrollment.participation_status == "alert"
        assert world.awa_enrollment.status == "confirmed"  # une alerte n'est jamais une sanction

    def test_excused_absence_is_not_an_absence(self, world, held_seance):
        activate("consecutive_absences")
        held_seance(3, {world.awa_enrollment: "absent"})
        held_seance(1, {world.awa_enrollment: "excused"})
        run()
        assert not Alert.objects.exists()

    def test_same_fact_is_not_added_twice_nor_reopens_a_closed_alert(self, world, held_seance):
        from apps.retention import services

        activate("consecutive_absences")
        held_seance(3, {world.awa_enrollment: "absent"})
        held_seance(1, {world.awa_enrollment: "absent"})
        run()
        run()
        alert = Alert.objects.get()
        assert len(alert.facts) == 1
        services.transition(
            actor=world.pedagogy, alert=alert, state="closed_no_action", reason="Malade, revenu"
        )
        run()
        assert Alert.objects.count() == 1


def test_absence_rate_and_lateness_open_watch_alert(world, held_seance):
    activate("absence_rate", window_days=28, min_rate=0.3)
    activate("repeated_lateness", count=2, window_days=28)
    held_seance(10, {world.awa_enrollment: "late"})
    held_seance(6, {world.awa_enrollment: "absent"})
    held_seance(2, {world.awa_enrollment: "late"})
    held_seance(40, {world.awa_enrollment: "absent"})  # hors période
    run()
    alert = Alert.objects.get()
    assert alert.state == "watch"
    facts = {f["rule"]: f for f in alert.facts}
    assert facts["absence_rate"]["values"]["rate"] == round(1 / 3, 4)
    assert facts["repeated_lateness"]["values"]["lateness"] == 2
    world.awa_enrollment.refresh_from_db()
    assert world.awa_enrollment.participation_status == "watch"


def test_new_fact_is_appended_to_open_alert(world, held_seance):
    activate("repeated_lateness", count=1, window_days=28)
    held_seance(5, {world.awa_enrollment: "late"})
    run()
    held_seance(1, {world.awa_enrollment: "late"})
    run()
    alert = Alert.objects.get()
    assert len(alert.facts) == 2
    assert alert.events.filter(kind="signal").count() == 2


def test_missing_submissions(world):
    from apps.learning import services as learning

    activate("missing_submissions", count=2)
    for title in ("Quiz", "Exercice"):
        assignment = learning.create_assignment(
            actor=world.trainer,
            cohort=world.cohort,
            data={"title": title, "kind": "quiz", "due_at": timezone.now() - datetime.timedelta(days=1)},
        )
        assignment = learning.publish_assignment(actor=world.trainer, assignment=assignment)
        learning.submit(
            actor=world.moussa.user,
            assignment=assignment,
            enrollment=world.moussa_enrollment,
            link="https://exemple.sn",
        )
    run()
    alert = Alert.objects.get()
    assert alert.enrollment == world.awa_enrollment
    assert alert.facts[0]["values"]["assignments"] == ["Quiz", "Exercice"]


def test_grade_drop(world):
    from apps.learning import services as learning

    activate("grade_drop", drop=4)
    first, second = world.course.modules.order_by("order")
    for module, score in ((first, 15), (second, 10)):
        assignment = learning.create_assignment(
            actor=world.trainer,
            cohort=world.cohort,
            data={"title": module.title, "kind": "quiz", "module": module, "due_at": timezone.now()},
        )
        assignment = learning.publish_assignment(actor=world.trainer, assignment=assignment)
        submission = learning.submit(
            actor=world.awa.user,
            assignment=assignment,
            enrollment=world.awa_enrollment,
            link="https://exemple.sn",
        )
        learning.grade_submission(actor=world.trainer, submission=submission, score=score, publish=True)
    run()
    fact = Alert.objects.get().facts[0]
    assert fact["values"]["difference"] == "5.00" and fact["values"]["drop"] == 4


def test_only_confirmed_enrollments_of_active_cohorts(world, held_seance):
    activate("consecutive_absences")
    held_seance(3, {world.awa_enrollment: "absent", world.moussa_enrollment: "absent"})
    held_seance(1, {world.awa_enrollment: "absent", world.moussa_enrollment: "absent"})
    world.moussa_enrollment.status = "suspended"
    world.moussa_enrollment.save()
    run()
    assert list(Alert.objects.values_list("enrollment", flat=True)) == [world.awa_enrollment.pk]
