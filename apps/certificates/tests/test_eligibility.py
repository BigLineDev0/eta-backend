"""Calcul de l'éligibilité (ATT-002, REGLES_METIER §8.2) : seuls les critères définis s'appliquent, chacun
avec la valeur constatée et l'élément manquant."""

from decimal import Decimal

import pytest

from apps.certificates.eligibility import eligibility
from apps.cohorts.models import Cohort


def by_code(result):
    return {item["code"]: item for item in result["criteria"]}


@pytest.mark.django_db
class TestDefaults:
    def test_default_criteria_are_assignments_and_program(self, world):
        result = eligibility(world.awa_enrollment)
        assert [item["code"] for item in result["criteria"]] == ["mandatory_assignments", "program"]
        criteria = by_code(result)
        assert criteria["mandatory_assignments"]["met"] is True
        assert criteria["mandatory_assignments"]["detail"] == "Aucun devoir obligatoire publié."
        assert criteria["program"]["met"] is False
        assert criteria["program"]["detail"] == "0 module terminé sur 2."
        assert result["all_met"] is False

    def test_no_criterion_left_means_all_met(self, world, criteria):
        criteria(require_mandatory_assignments=False, require_program_completion=False)
        result = eligibility(world.awa_enrollment)
        assert result == {"criteria": [], "all_met": True}


@pytest.mark.django_db
class TestAttendance:
    def test_rate_uses_the_attendance_rule(self, world, criteria, held_seance):
        """Retard compté présent, absence justifiée exclue (§6.3) : 2 / 3."""
        criteria(min_attendance_rate="0.80")
        for status in ("present", "late", "absent", "excused"):
            held_seance({world.awa_enrollment: status})
        item = by_code(eligibility(world.awa_enrollment))["attendance"]
        assert item["value"] == Decimal("0.6667")
        assert item["threshold"] == Decimal("0.80")
        assert item["met"] is False
        assert item["detail"] == "Assiduité de 66,7 % pour un seuil de 80 %."

    def test_rate_at_threshold_is_met(self, world, criteria, held_seance):
        criteria(min_attendance_rate="0.75")
        for status in ("present", "present", "late", "absent"):
            held_seance({world.awa_enrollment: status})
        item = by_code(eligibility(world.awa_enrollment))["attendance"]
        assert item["met"] is True
        assert item["detail"] == "Assiduité de 75 % (seuil : 75 %)."

    def test_no_attendance_taken_is_not_met(self, world, criteria):
        criteria(min_attendance_rate="0.80")
        item = by_code(eligibility(world.awa_enrollment))["attendance"]
        assert (item["met"], item["value"]) == (False, None)
        assert "non calculable" in item["detail"]


@pytest.mark.django_db
class TestMandatoryAssignments:
    def test_missing_items_are_listed(self, world, make_assignment, submit, grade):
        project = make_assignment(title="Projet final", is_mandatory=True)
        oral = make_assignment(title="Oral", is_mandatory=True, submission_mode="none")
        make_assignment(title="Exercice facultatif")  # non obligatoire : ignoré
        make_assignment(title="Brouillon", is_mandatory=True, publish=False)  # non publié : ignoré
        submit(project, world.awa_enrollment)
        from apps.learning import services

        services.grade_in_session(
            actor=world.trainer, assignment=oral, enrollment=world.awa_enrollment, score=14, publish=True
        )
        awa = by_code(eligibility(world.awa_enrollment))["mandatory_assignments"]
        assert (awa["met"], awa["done"], awa["total"], awa["missing"]) == (True, 2, 2, [])

        moussa = by_code(eligibility(world.moussa_enrollment))["mandatory_assignments"]
        assert (moussa["met"], moussa["done"], moussa["total"]) == (False, 0, 2)
        assert [item["title"] for item in moussa["missing"]] == ["Projet final", "Oral"]
        assert moussa["detail"] == "0 devoir obligatoire rendu sur 2."

    def test_in_session_grade_counts_once_published(self, world, make_assignment):
        from apps.learning import services

        oral = make_assignment(title="Oral", is_mandatory=True, submission_mode="none")
        services.grade_in_session(
            actor=world.trainer, assignment=oral, enrollment=world.awa_enrollment, score=14, publish=False
        )
        assert by_code(eligibility(world.awa_enrollment))["mandatory_assignments"]["met"] is False


@pytest.mark.django_db
class TestAverage:
    def test_published_grades_only(self, world, criteria, make_assignment, submit, grade):
        criteria(min_average="10")
        first, second = make_assignment(title="Devoir 1"), make_assignment(title="Devoir 2")
        grade(submit(first, world.awa_enrollment), 12)
        grade(submit(second, world.awa_enrollment), 2, publish=False)
        item = by_code(eligibility(world.awa_enrollment))["average"]
        assert (item["met"], item["value"]) == (True, Decimal("12.00"))
        assert item["detail"] == "Moyenne de 12/20 (minimum : 10/20)."

    def test_below_minimum_and_without_grades(self, world, criteria, make_assignment, submit, grade):
        criteria(min_average="10")
        assert by_code(eligibility(world.awa_enrollment))["average"]["detail"] == "Aucune note publiée."
        grade(submit(make_assignment(), world.awa_enrollment), Decimal("9.5"))
        item = by_code(eligibility(world.awa_enrollment))["average"]
        assert item["met"] is False
        assert item["detail"] == "Moyenne de 9,5/20 pour un minimum de 10/20."


@pytest.mark.django_db
class TestProgram:
    def test_all_modules_done(self, world, finish_program):
        finish_program()
        item = by_code(eligibility(world.awa_enrollment))["program"]
        assert (item["met"], item["done"], item["total"]) == (True, 2, 2)

    def test_closed_cohort_counts_as_finished(self, world):
        Cohort.objects.filter(pk=world.cohort.pk).update(status="closed")
        world.awa_enrollment.cohort.refresh_from_db()
        item = by_code(eligibility(world.awa_enrollment))["program"]
        assert (item["met"], item["detail"]) == (True, "Session clôturée.")
