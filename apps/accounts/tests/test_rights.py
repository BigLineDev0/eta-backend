import pytest

from apps.accounts.choices import STAFF_ROLE_FUNCTIONS, Role, StaffFunction, UserKind
from apps.accounts.rights import ALL_CAPABILITIES, CAPABILITIES, capabilities_for

PED, FIN, ADM = StaffFunction.PEDAGOGY, StaffFunction.FINANCE, StaffFunction.ADMIN


def test_matrix_only_lists_the_manager_blocks():
    """L'administrateur n'apparaît pas dans la matrice : il détient tout (`capabilities_for`)."""
    for code, functions in CAPABILITIES.items():
        assert functions <= {PED, FIN}, code


def test_admin_holds_every_capability():
    assert capabilities_for([ADM]) == ALL_CAPABILITIES
    assert capabilities_for([ADM, PED]) == ALL_CAPABILITIES


def test_manager_role_is_pedagogy_plus_finance_without_admin_only_rights():
    manager = capabilities_for(STAFF_ROLE_FUNCTIONS[Role.MANAGER])
    admin_only = {code for code, functions in CAPABILITIES.items() if not functions}
    assert manager == ALL_CAPABILITIES - admin_only
    assert {"user.manage", "payment.cancel_approve", "audit.view", "dashboard.global"} <= admin_only


def test_functions_are_cumulative():
    both = capabilities_for([StaffFunction.PEDAGOGY, StaffFunction.FINANCE])
    assert "certificate.validate" in both and "payment.record" in both
    assert both == capabilities_for([StaffFunction.PEDAGOGY]) | capabilities_for([StaffFunction.FINANCE])


def test_no_function_means_no_capability():
    assert capabilities_for([]) == frozenset()


@pytest.mark.parametrize(
    ("code", "allowed"),
    [
        # Actions déjà utilisées par le prototype frontend (demo/profiles.js).
        ("lead.update", {"finance"}),
        ("payment.record", {"finance"}),
        ("certificate.validate", {"pedagogy"}),
        ("alert.act", {"pedagogy"}),
        # Points de détail de REGLES_METIER §1.2.
        ("admission.decide", {"pedagogy", "finance"}),
        ("payment.cancel_request", {"finance"}),
        ("payment.cancel_approve", set()),
        ("dropout.confidential", {"pedagogy"}),
        ("audit.view", set()),
        ("user.manage", set()),
    ],
)
def test_key_rules_of_the_matrix(code, allowed):
    assert set(CAPABILITIES[code]) == allowed


@pytest.mark.django_db
class TestUserRights:
    def test_students_and_trainers_have_no_team_capability(self, make_user):
        assert make_user(kind=UserKind.STUDENT).capabilities == frozenset()
        assert make_user(kind=UserKind.TRAINER).capabilities == frozenset()

    def test_inactive_account_has_no_capability(self, make_user):
        user = make_user(kind=UserKind.STAFF, functions=["admin"], is_active=False)
        assert user.capabilities == frozenset()

    @pytest.mark.parametrize(
        ("kind", "functions", "home"),
        [
            (UserKind.STUDENT, [], "/espace/apprenant"),
            (UserKind.TRAINER, [], "/espace/formateur"),
            (UserKind.STAFF, ["pedagogy"], "/espace/equipe"),
            (UserKind.STAFF, ["finance", "pedagogy"], "/espace/equipe"),
            (UserKind.STAFF, ["admin"], "/espace/equipe/pilotage"),
        ],
    )
    def test_home_page(self, make_user, kind, functions, home):
        assert make_user(kind=kind, functions=functions).home == home

    @pytest.mark.parametrize(
        ("kind", "functions", "role"),
        [
            (UserKind.STUDENT, [], Role.STUDENT),
            (UserKind.TRAINER, [], Role.TRAINER),
            (UserKind.STAFF, ["finance", "pedagogy"], Role.MANAGER),
            (UserKind.STAFF, ["finance"], Role.MANAGER),
            (UserKind.STAFF, ["admin"], Role.ADMIN),
            (UserKind.STAFF, [], None),
        ],
    )
    def test_role(self, make_user, kind, functions, role):
        assert make_user(kind=kind, functions=functions).role == role
