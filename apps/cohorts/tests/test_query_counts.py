"""Le nombre de requêtes SQL des listes principales ne grandit pas avec le nombre d'éléments."""

import pytest

pytestmark = pytest.mark.django_db


def test_public_course_detail_and_list(api_client, make_course, make_session, django_assert_max_num_queries):
    for _ in range(5):
        make_session(course=make_course(modules=4))
    with django_assert_max_num_queries(2):
        api_client.get("/api/v1/courses/")
    slug = make_course().slug
    with django_assert_max_num_queries(4):
        api_client.get(f"/api/v1/courses/{slug}/")


def test_sessions_list(client_for, staff, make_session, django_assert_max_num_queries):
    client = client_for(staff("pedagogy"))
    for _ in range(8):
        make_session()
    with django_assert_max_num_queries(6):
        response = client.get("/api/v1/sessions/")
    assert response.json()["count"] == 8


def test_cohorts_list(client_for, staff, make_cohort, make_trainer, django_assert_max_num_queries):
    client = client_for(staff("pedagogy"))
    for _ in range(8):
        make_cohort(trainer=make_trainer())
    with django_assert_max_num_queries(8):
        response = client.get("/api/v1/cohorts/")
    assert response.json()["count"] == 8
