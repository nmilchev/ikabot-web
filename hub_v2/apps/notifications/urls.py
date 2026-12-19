from django.urls import path

from . import views

app_name = "notifications"

urlpatterns = [
    path("", views.CenterView.as_view(), name="center"),
    path("sino/", views.BellListView.as_view(), name="bell"),
    path("contador/", views.BellCountView.as_view(), name="count"),
    path("lidos/", views.MarkReadView.as_view(), name="read-all"),
    path("novidades/", views.ReleaseNotesView.as_view(), name="releases"),
    path("preferencias/", views.PreferencesView.as_view(), name="preferences"),
    path("<uuid:pk>/", views.NoticeDetailView.as_view(), name="detail"),
    path("<uuid:pk>/abrir/", views.OpenView.as_view(), name="open"),
    path("<uuid:pk>/lido/", views.MarkReadView.as_view(), name="read"),
    path("<uuid:pk>/arquivar/", views.ArchiveView.as_view(), name="archive"),
]
