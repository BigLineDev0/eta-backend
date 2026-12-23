"""Une session = une promotion (décision du 22/12/2026).

- chaque session sans promotion reçoit la sienne, avec l'avancement de son programme ;
- chaque promotion prend le libellé de sa session (l'interface ne parle plus que de sessions) ;
- les inscriptions sans promotion sont rattachées à celle de leur session.

Refusée si une session compte plusieurs promotions : la décision de fusion revient à l'académie.
"""

from django.db import migrations

STATUS_BY_SESSION = {"closed": "closed", "archived": "archived"}


def forwards(apps, schema_editor):
    Session = apps.get_model("cohorts", "Session")
    Cohort = apps.get_model("cohorts", "Cohort")
    CohortModule = apps.get_model("cohorts", "CohortModule")
    Module = apps.get_model("catalog", "Module")
    Enrollment = apps.get_model("students", "Enrollment")

    for session in Session.objects.all():
        cohorts = list(Cohort.objects.filter(session=session))
        if len(cohorts) > 1:
            raise RuntimeError(
                f"La session {session.pk} compte {len(cohorts)} promotions : "
                "regroupez-les avant d'appliquer cette migration."
            )
        if cohorts:
            cohort = cohorts[0]
            if cohort.name != session.label:
                cohort.name = session.label[:120]
                cohort.save(update_fields=["name"])
        else:
            cohort = Cohort.objects.create(
                session=session,
                name=session.label[:120],
                status=STATUS_BY_SESSION.get(session.status, "active"),
            )
            CohortModule.objects.bulk_create(
                CohortModule(cohort=cohort, module=module)
                for module in Module.objects.filter(course_id=session.course_id)
            )
        Enrollment.objects.filter(session=session, cohort__isnull=True).update(cohort=cohort)


class Migration(migrations.Migration):
    dependencies = [
        ("cohorts", "0001_initial"),
        ("catalog", "0005_alter_certificationcriteria_document_label"),
        ("students", "0002_student_documents"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
